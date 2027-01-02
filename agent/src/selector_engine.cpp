// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "selector_engine.h"

#include <QSet>
#include <QVector>

#include <algorithm>

#include "dispatcher.h"
#include "object_registry.h"
#include "widget_backend.h"

#include <QCheckBox>
#include <QLabel>
#include <QMetaObject>
#include <QTextDocument>
#include <QTextDocumentFragment>
#include <QVariant>

#include <initializer_list>

#ifdef LIBERAQT_HAVE_QUICK
#  include "quick_backend.h"
#endif

namespace liberaqt {

Selector Selector::fromJson(const QVariantMap &json)
{
    Selector selector;
    selector.source = json.value(QStringLiteral("source")).toString();
    const QVariantList steps = json.value(QStringLiteral("steps")).toList();
    for (const QVariant &raw : steps) {
        const QVariantMap map = raw.toMap();
        Step step;
        step.type = map.value(QStringLiteral("type")).toString();
        step.exactType = map.value(QStringLiteral("exact_type")).toBool();
        step.objectName = map.value(QStringLiteral("objectName")).toString();
        step.directChild = map.value(QStringLiteral("direct_child")).toBool();
        if (map.contains(QStringLiteral("index"))) {
            step.index = map.value(QStringLiteral("index")).toInt();
            step.hasIndex = true;
        }
        for (const QVariant &a : map.value(QStringLiteral("attrs")).toList()) {
            const QVariantMap am = a.toMap();
            Attr attr;
            attr.key = am.value(QStringLiteral("key")).toString();
            attr.op = am.value(QStringLiteral("op")).toString();
            attr.value = am.value(QStringLiteral("value")).toString();
            if (attr.op == QLatin1String("~=")) {
                // A broken one matches nothing, and was reported as an object that is not there.
                attr.pattern.setPattern(attr.value);
                if (!attr.pattern.isValid()) {
                    const QString test = QStringLiteral("[%1~='%2']").arg(attr.key, attr.value);
                    throw CommandError(
                        ErrorCode::InvalidParams,
                        QStringLiteral("%1 is not a regular expression: %2 at offset %3")
                            .arg(test, attr.pattern.errorString(),
                                 QString::number(attr.pattern.patternErrorOffset())),
                        {{QStringLiteral("selector"), test}});
                }
            }
            step.attrs.append(attr);
        }
        step.states = map.value(QStringLiteral("states")).toStringList();
        // :has(...) arrives as a whole nested selector, so it parses through the same path.
        if (map.contains(QStringLiteral("has"))) {
            step.has = std::make_shared<Selector>(
                Selector::fromJson(map.value(QStringLiteral("has")).toMap()));
        }
        if (map.contains(QStringLiteral("parent"))) {
            step.parent = std::make_shared<Selector>(
                Selector::fromJson(map.value(QStringLiteral("parent")).toMap()));
        }
        if (map.contains(QStringLiteral("has_not"))) {
            step.hasNot = std::make_shared<Selector>(
                Selector::fromJson(map.value(QStringLiteral("has_not")).toMap()));
        }
        selector.steps.append(step);
    }
    return selector;
}

SelectorEngine::SelectorEngine(ObjectRegistry &registry)
    : m_registry(registry)
{
}

namespace {

bool isOneOf(const QObject *object, std::initializer_list<const char *> types)
{
    return std::any_of(types.begin(), types.end(),
                       [object](const char *type) { return object->inherits(type); });
}

// Whether Qt takes an '&' in an object's caption for the mark of an accelerator.
bool hasMnemonics(const QObject *object)
{
    if (const auto *label = qobject_cast<const QLabel *>(object))
        return label->buddy();
    return isOneOf(object, {"QAbstractButton", "QAction", "QMenu", "QGroupBox", "QDockWidget",
                            "QQuickAbstractButton", "QQuickAction", "QQuickMenu"});
}

// What a label shows. Its text may be the source of that, with the markup in it.
QString labelText(const QLabel *label)
{
    const QString text = label->text();
    const Qt::TextFormat format = label->textFormat();
    if (format == Qt::RichText || (format == Qt::AutoText && Qt::mightBeRichText(text)))
        return QTextDocumentFragment::fromHtml(text).toPlainText();
    return text;
}

} // namespace

bool SelectorEngine::isField(const QObject *object)
{
    return isOneOf(object, {"QLineEdit", "QAbstractSpinBox", "QTextEdit", "QPlainTextEdit",
                            "QComboBox", "QKeySequenceEdit", "QQuickTextInput", "QQuickTextEdit",
                            "QQuickComboBox"});
}

QString SelectorEngine::withoutMnemonics(const QString &caption)
{
    QString shown;
    shown.reserve(caption.size());
    for (int i = 0; i < caption.size(); ++i) {
        if (caption.at(i) == QLatin1Char('&') && ++i == caption.size())
            break;
        shown.append(caption.at(i));
    }
    return shown;
}

QString SelectorEngine::displayText(const QObject *object)
{
    if (isField(object)) {
        for (const char *key : {"text", "plainText", "displayText", "currentText", "keySequence"}) {
            const QVariant value = object->property(key);
            if (value.isValid())
                return value.toString();
        }
        return {};
    }
    const auto *label = qobject_cast<const QLabel *>(object);
    for (const char *key : {"text", "title", "windowTitle", "plainText", "currentText",
                            "displayText"}) {
        const QVariant value = object->property(key);
        if (!value.isValid() || !value.canConvert<QString>())
            continue;
        const QString text = label && qstrcmp(key, "text") == 0 ? labelText(label)
                                                                : value.toString();
        if (!text.isEmpty())
            return (hasMnemonics(object) ? withoutMnemonics(text) : text).simplified();
    }
    return {};
}

bool SelectorEngine::matchesType(const QObject *object, const Step &step)
{
    if (step.type.isEmpty() || step.type == QLatin1String("*"))
        return true;

    const QMetaObject *meta = object->metaObject();
    const QByteArray wanted = step.type.toUtf8();

    if (step.exactType)
        return meta->className() == wanted;

    for (const QMetaObject *m = meta; m; m = m->superClass()) {
        if (wanted == m->className())
            return true;
    }

#ifdef LIBERAQT_HAVE_QUICK
    // QML types report a mangled C++ class name (Button_QMLTYPE_42). Match the declared QML type
    // name too, because that is what the test author sees in the .qml file.
    if (QuickBackend::qmlTypeName(object) == step.type)
        return true;
#endif
    return false;
}

QString SelectorEngine::attrValue(const QObject *object, const QString &key)
{
    if (key == QLatin1String("text"))
        return displayText(object).simplified();
    if (key == QLatin1String("objectName"))
        return object->objectName();
    const QVariant value = object->property(key.toUtf8().constData());
    if (!value.isValid())
        return {};
    // These two agree with the states of the same name. A dock behind another tab is visible to Qt,
    // so it was neither :visible nor [visible='false'], and a box with a dash was [checked='true'].
    if (key == QLatin1String("visible"))
        return QVariant(WidgetBackend::isShown(object)).toString();
    if (key == QLatin1String("checked")) {
        const auto state = checkState(object);
        if (!state || *state == Qt::PartiallyChecked)
            return {};
        return QVariant(*state == Qt::Checked).toString();
    }
    return value.toString();
}

bool SelectorEngine::matchesAttr(const QObject *object, const Attr &attr)
{
    const QString actual = attrValue(object, attr.key);
    const QString &expected = attr.value;
    if (attr.op == QLatin1String("="))
        return actual.simplified() == expected.simplified();
    if (attr.op == QLatin1String("!="))
        return actual.simplified() != expected.simplified();
    if (attr.op == QLatin1String("*="))
        return actual.contains(expected);
    if (attr.op == QLatin1String("^="))
        return actual.startsWith(expected);
    if (attr.op == QLatin1String("$="))
        return actual.endsWith(expected);
    if (attr.op == QLatin1String("~="))
        return attr.pattern.match(actual).hasMatch();
    return false;
}

std::optional<Qt::CheckState> SelectorEngine::checkState(const QObject *object)
{
    // A plain button has `checked` too, false whatever is done to it, so check() pressed the button
    // and then said that it was still unchecked. In a group box with no tick box it is true.
    const QVariant checkable = object->property("checkable");
    const QVariant checked = object->property("checked");
    if (!checked.isValid() || (checkable.isValid() && !checkable.toBool()))
        return std::nullopt;

    // Qt calls a check box with three states checked while it shows the dash of the third one. To a
    // user it is not: check() stopped there, half way to the tick.
    if (const auto *box = qobject_cast<const QCheckBox *>(object))
        return box->checkState();
    const QVariant state = object->property("checkState");      // of a Qt Quick one
    if (state.isValid())
        return static_cast<Qt::CheckState>(state.toInt());
    return checked.toBool() ? Qt::Checked : Qt::Unchecked;
}

bool SelectorEngine::matchesState(const QObject *object, const QString &state)
{
    if (state == QLatin1String("checked"))
        return checkState(object) == Qt::Checked;
    if (state == QLatin1String("visible"))
        return WidgetBackend::isShown(object);

    // Every other state reads the property of the same name -- except :focused, which no Qt class
    // names that way: a widget calls it "focus", a Quick item "activeFocus" (its own "focus" is
    // only focus within its scope). Read by name, :focused matched nothing, ever.
    if (state == QLatin1String("focused")) {
        for (const char *name : {"activeFocus", "focus"}) {
            const QVariant value = object->property(name);
            if (value.isValid())
                return value.toBool();
        }
        return false;
    }
    const QVariant value = object->property(state.toUtf8().constData());
    return value.isValid() && value.toBool();
}

bool SelectorEngine::matchesStep(const QObject *object, const Step &step)
{
    // Objects the agent itself put into the tree -- the highlight overlay -- never match. A
    // debugging aid that changed what selectors found would be worse than no aid at all.
    if (object->property(LIBERAQT_INTERNAL_PROPERTY).toBool())
        return false;
    if (!matchesType(object, step))
        return false;
    if (!step.objectName.isEmpty() && object->objectName() != step.objectName)
        return false;
    for (const Attr &attr : step.attrs) {
        // Reserved for the client. has_not used to travel as `__has_not` and was skipped right
        // here, so filter(has_not=...) matched everything; it is a field of the step now.
        if (attr.key.startsWith(QLatin1String("__")))
            continue;
        if (!matchesAttr(object, attr))
            return false;
    }
    for (const QString &state : step.states) {
        if (!matchesState(object, state))
            return false;
    }
    return true;
}

QList<QObject *> SelectorEngine::rootObjects() const
{
    QList<QObject *> roots;
    const QList<QObject *> windows = WidgetBackend::topLevels();
    for (QObject *window : windows) {
        // Only genuine roots. A dialog, a menu and a popup are all windows *and* QObject children
        // of the widget that owns them, so they are already reached by walking that owner. Adding
        // them here as well walks their subtrees a second time -- measured on qmleasing as 168
        // widgets reported where only 150 exist.
        if (window->isWidgetType() && window->parent())
            continue;
        roots.append(window);
    }
    return roots;
}

QList<QObject *> SelectorEngine::visualChildren(QObject *parent)
{
    QList<QObject *> result = parent->children();
#ifdef LIBERAQT_HAVE_QUICK
    QuickBackend::appendVisualChildren(parent, result);
#endif
    return result;
}

// A candidate satisfies :has(...) when the nested selector matches anything beneath it. The
// limit of 1 matters: this is an existence question asked once per candidate, and searching a
// whole subtree to completion when the first hit settles it turns a filter into a crawl.
bool SelectorEngine::matchesHas(QObject *object, const Step &step)
{
    if (step.has && find(*step.has, object, 1).isEmpty())
        return false;
    // has_not, the negation: one match beneath the candidate is enough to rule it out.
    if (step.hasNot && !find(*step.hasNot, object, 1).isEmpty())
        return false;
    return true;
}

// :parent(...) walked backwards: the last step of the nested selector must match some ancestor,
// its predecessor must match an ancestor of *that*, and so on. Recursive rather than a single
// upward pass because `:parent(QDialog QFrame)` means "a QFrame ancestor that itself sits under a
// QDialog", and only trying the first matching QFrame would miss the arrangement where a second
// one further up is the one with the QDialog above it.
bool SelectorEngine::matchesParentChain(QObject *object, const Selector &want, int stepIndex)
{
    if (stepIndex < 0)
        return true;
    const Step &step = want.steps.at(stepIndex);
    for (QObject *ancestor = object->parent(); ancestor; ancestor = ancestor->parent()) {
        if (matchesStep(ancestor, step) && matchesHas(ancestor, step)
            && matchesParentChain(ancestor, want, stepIndex - 1)) {
            return true;
        }
    }
    return false;
}

bool SelectorEngine::matchesParent(QObject *object, const Step &step)
{
    if (!step.parent || step.parent->steps.isEmpty())
        return true;
    return matchesParentChain(object, *step.parent, step.parent->steps.size() - 1);
}

bool SelectorEngine::matchesSelector(QObject *object, const Selector &want)
{
    if (want.steps.isEmpty())
        return true;
    const Step &last = want.steps.last();
    if (!matchesStep(object, last) || !matchesHas(object, last) || !matchesParent(object, last))
        return false;
    // Everything before the last step has to be satisfied by objects further up, which is the
    // same backwards walk :parent() performs.
    return matchesParentChain(object, want, want.steps.size() - 2);
}

void SelectorEngine::searchItem(QObject *view, const QList<QObject *> &widgets)
{
    m_itemView = view;
    m_itemWidgets = widgets;
}

QList<QObject *> SelectorEngine::find(const Selector &selector, QObject *root, int limit,
                                      int *failedStep)
{
    QList<QObject *> current = root ? QList<QObject *>{root} : rootObjects();

    for (int stepIndex = 0; stepIndex < selector.steps.size(); ++stepIndex) {
        const Step &step = selector.steps.at(stepIndex);
        QList<QObject *> next;
        // Each object is considered once per step, where the walk first reaches it, because
        // there are two ways to reach one object more than once. A Qt Quick item whose visual
        // parent is not its QObject parent is a child of both -- every child declared on a Qt
        // Quick Controls control, which draws it inside its contentItem. And a descendant step
        // is searched beneath every scope the step before it matched, so an object inside
        // nested scopes is reached from each of them. Both used to collect it again: Qt's
        // Layouts example matched its 4 TextFields 16 times and called a selector naming one
        // of them ambiguous, `QWidget QLineEdit` found Assistant's 5 fields 10 times, and
        // `:nth(1)` named the same object as `:nth(0)`. Skipping a node already seen skips
        // its subtree as well, which a descendant step has already walked from that node.
        QSet<QObject *> seen;

        for (QObject *scope : current) {
            // Depth-first, insertion-ordered walk. Deterministic by construction.
            QList<QObject *> stack =
                scope == m_itemView ? m_itemWidgets : visualChildren(scope);
            while (!stack.isEmpty()) {
                QObject *candidate = stack.takeFirst();
                if (seen.contains(candidate))
                    continue;
                seen.insert(candidate);
                if (matchesStep(candidate, step) && matchesHas(candidate, step)
                    && matchesParent(candidate, step))
                    next.append(candidate);
                if (!step.directChild) {
                    const QList<QObject *> grandChildren = visualChildren(candidate);
                    for (int i = grandChildren.size() - 1; i >= 0; --i)
                        stack.prepend(grandChildren.at(i));
                }
            }
        }

        if (step.hasIndex && !next.isEmpty()) {
            const int idx = step.index < 0 ? next.size() + step.index : step.index;
            next = (idx >= 0 && idx < next.size()) ? QList<QObject *>{next.at(idx)}
                                                   : QList<QObject *>{};
        }

        current = next;
        if (current.isEmpty()) {
            if (failedStep)
                *failedStep = stepIndex;
            break;
        }
    }

    if (limit > 0 && current.size() > limit)
        current = current.mid(0, limit);
    return current;
}

namespace {

// Case-insensitive edit distance: how far a near miss's value is from the one asked for.
int editDistance(const QString &a, const QString &b)
{
    const QString x = a.toCaseFolded();
    const QString y = b.toCaseFolded();
    QVector<int> row(y.size() + 1);
    for (int j = 0; j <= y.size(); ++j)
        row[j] = j;
    for (int i = 1; i <= x.size(); ++i) {
        int diagonal = row[0];
        row[0] = i;
        for (int j = 1; j <= y.size(); ++j) {
            const int above = row[j];
            const int substitute = diagonal + (x.at(i - 1) == y.at(j - 1) ? 0 : 1);
            row[j] = qMin(qMin(above + 1, row[j - 1] + 1), substitute);
            diagonal = above;
        }
    }
    return row[y.size()];
}

// 0 for the same text, 1 for nothing in common.
double textDistance(const QString &actual, const QString &wanted)
{
    const auto longest = qMax(actual.size(), wanted.size());
    return longest == 0 ? 0.0 : double(editDistance(actual, wanted)) / double(longest);
}

// Past this many candidates the ranking stops reading more. A type as broad as QWidget matches
// thousands of objects in a real application, and a not-found error must not take seconds to
// explain itself.
constexpr int MaxCandidates = 1000;

// How much of a near miss's text is told. A log view's is all that was ever written to it.
constexpr int MaxText = 100;

struct Candidate
{
    QObject *object = nullptr;
    QStringList failed;
    QVariantMap values;         // what the attributes that failed read instead
    double distance = 0.0;
};

QString shortened(const QString &text)
{
    return text.size() > MaxText ? text.left(MaxText) + QChar(0x2026) : text;
}

} // namespace

QVariantList SelectorEngine::nearMisses(const Selector &selector, int step, QObject *root,
                                        int limit)
{
    QVariantList result;
    if (step < 0 || step >= selector.steps.size())
        return result;

    // Relax the step to its type alone, find what that matches, then rank every candidate by the
    // predicates it fails and how far off it is. Ranking is the point: taking the first few in
    // tree order listed Assistant's first five tool buttons for `text='Zoom inn'`, and never the
    // "Zoom in" button that was the 23rd.
    const Step wanted = selector.steps.at(step);
    Selector relaxed;
    relaxed.steps = selector.steps.mid(0, step + 1);
    Step &last = relaxed.steps.last();
    last.attrs.clear();
    last.states.clear();
    last.objectName.clear();
    last.hasIndex = false;
    last.has.reset();
    last.hasNot.reset();
    last.parent.reset();

    QObjectList found = find(relaxed, root, 0);

    // An object that is there, but further down than a `>` allows, is the nearest miss there is.
    const QObjectList direct = found;
    if (wanted.directChild) {
        last.directChild = false;
        found = find(relaxed, root, 0);
    }

    // Relaxing everything *except* the type means a typo'd type relaxes to itself and finds
    // nothing -- so the best diagnostic in the product switched off for the commonest mistake
    // of all. When the type alone matches nothing, drop it too; the ranking then puts the
    // nearest class names first, so "QPushButtonn" leads with the QPushButtons.
    bool typeDropped = false;
    if (found.isEmpty() && !last.type.isEmpty() && last.type != QStringLiteral("*")) {
        last.type.clear();
        found = find(relaxed, root, 0);
        typeDropped = true;
    }
    if (found.size() > MaxCandidates)
        found = found.mid(0, MaxCandidates);

    QVector<Candidate> ranked;
    ranked.reserve(found.size());
    for (QObject *object : found) {
        Candidate candidate;
        candidate.object = object;
        if (typeDropped) {
            candidate.failed.append(QStringLiteral("type"));
            candidate.distance +=
                textDistance(QString::fromUtf8(object->metaObject()->className()), wanted.type);
        }
        // `#name` is held apart from the attributes, so it used to be dropped without ever
        // being reported: a typo'd `#name` listed every candidate with no failed predicate.
        if (!wanted.objectName.isEmpty() && object->objectName() != wanted.objectName) {
            candidate.failed.append(QStringLiteral("objectName"));
            candidate.distance += textDistance(object->objectName(), wanted.objectName);
        }
        for (const Attr &attr : wanted.attrs) {
            if (attr.key.startsWith(QLatin1String("__")) || matchesAttr(object, attr))
                continue;
            const QString actual = attrValue(object, attr.key).simplified();
            candidate.failed.append(attr.key);
            if (!WidgetBackend::isSecret(object, attr.key.toUtf8()))
                candidate.values.insert(attr.key, shortened(actual));
            const bool literal = attr.op == QLatin1String("=") || attr.op == QLatin1String("*=")
                                 || attr.op == QLatin1String("^=")
                                 || attr.op == QLatin1String("$=");
            candidate.distance += literal ? textDistance(actual, attr.value.simplified()) : 1.0;
        }
        for (const QString &state : wanted.states) {
            if (!matchesState(object, state)) {
                candidate.failed.append(QLatin1Char(':') + state);
                candidate.distance += 1.0;
            }
        }
        if (wanted.has && find(*wanted.has, object, 1).isEmpty()) {
            candidate.failed.append(QStringLiteral(":has"));
            candidate.distance += 1.0;
        }
        if (wanted.hasNot && !find(*wanted.hasNot, object, 1).isEmpty()) {
            candidate.failed.append(QStringLiteral("has_not"));
            candidate.distance += 1.0;
        }
        if (wanted.parent && !matchesParent(object, wanted)) {
            candidate.failed.append(QStringLiteral(":parent"));
            candidate.distance += 1.0;
        }
        if (wanted.directChild && !typeDropped && !direct.contains(object)) {
            candidate.failed.append(QStringLiteral(">"));
            candidate.distance += 1.0;
        }
        // One of the matches there are, which were too few for the position asked for.
        if (wanted.hasIndex && candidate.failed.isEmpty())
            candidate.failed.append(QStringLiteral(":nth"));
        ranked.append(candidate);
    }

    // Fewest failed predicates first, then the nearest values; stable, so ties keep tree order.
    std::stable_sort(ranked.begin(), ranked.end(), [](const Candidate &a, const Candidate &b) {
        if (a.failed.size() != b.failed.size())
            return a.failed.size() < b.failed.size();
        return a.distance < b.distance;
    });

    for (const Candidate &candidate : ranked) {
        if (limit > 0 && result.size() >= limit)
            break;
        QVariantMap entry = candidate.values;
        entry.insert(QStringLiteral("class"),
                     QString::fromUtf8(candidate.object->metaObject()->className()));
        entry.insert(QStringLiteral("objectName"), candidate.object->objectName());
        if (!WidgetBackend::isSecret(candidate.object))
            entry.insert(QStringLiteral("text"), shortened(displayText(candidate.object)));
        entry.insert(QStringLiteral("failed_predicates"), candidate.failed);
        result.append(entry);
    }
    return result;
}

} // namespace liberaqt
