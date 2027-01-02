// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <memory>
#include <optional>
#include <QRegularExpression>
#include <QStringList>
#include <QList>
#include <QString>
#include <QVariantList>
#include <QVariantMap>

class QObject;

namespace liberaqt {

class ObjectRegistry;

// Marks an object the agent created for its own purposes. Anything carrying it is invisible to
// the selector engine and to object.tree, so the tooling cannot perturb what it is inspecting.
#define LIBERAQT_INTERNAL_PROPERTY "__liberaqt_internal"

struct Attr
{
    QString key;
    QString op;     // "=", "*=", "^=", "$=", "~=", "!="
    QString value;
    QRegularExpression pattern; // the value of a "~="
};

// Declared ahead of Step so that a step can carry a nested selector for :has(...). Held by
// pointer because the two types are mutually recursive: a Selector owns Steps, and a Step may
// own a Selector.
struct Selector;

struct Step
{
    QString type;              // QMetaObject class name or QML type name; "*" or empty = any
    bool exactType = false;    // trailing '!' in the selector -> no inherits() walk
    QString objectName;
    QList<Attr> attrs;
    QStringList states;        // visible / enabled / checked / focused
    int index = -1;            // :nth(N); -1 = unset, -2 encodes :last
    bool directChild = false;
    bool hasIndex = false;

    // :has(...) -- keep only objects that contain a match for this selector somewhere beneath
    // them. Null when the step carries no :has. Evaluated by the engine rather than by
    // matchesStep(), because deciding it means searching a subtree.
    std::shared_ptr<Selector> has;

    // :parent(...) -- keep only objects with an ancestor matching this selector. The mirror of
    // :has(), which looks downwards. Null when the step carries no :parent.
    std::shared_ptr<Selector> parent;

    // filter(has_not=...) -- keep only objects with *no* match for this selector beneath them.
    // The negation of `has`, evaluated the same way. Null when the step carries none.
    std::shared_ptr<Selector> hasNot;
};

struct Selector
{
    QList<Step> steps;
    QString source;

    static Selector fromJson(const QVariantMap &json);
};

// Evaluates a parsed selector against the object tree.
//
// Traversal is depth-first in child-insertion order, which makes :nth(i) mean the same thing on
// every run -- non-negotiable for test stability.
class SelectorEngine
{
public:
    explicit SelectorEngine(ObjectRegistry &registry);

    // `failedStep`, if given, is told the first step that nothing satisfied.
    QList<QObject *> find(const Selector &selector, QObject *root, int limit = 0,
                          int *failedStep = nullptr);

    // Makes a search rooted at `view` one beneath a row of it: `widgets`, those shown in the row,
    // take the place of the view's children. A row's handle resolves to its view, so without this
    // `row.locator("QPushButton")` found the buttons of every row.
    void searchItem(QObject *view, const QList<QObject *> &widgets);

    // Objects that matched some but not all predicates of a step. Attached to `not_found` errors so
    // a failure explains itself: "found 3 QPushButton, none with text 'OK'; closest was 'Ok'".
    // Closest first: fewest failed predicates, then the nearest values, then tree order. The step
    // is the one that find() names: what comes after it was never looked for.
    QVariantList nearMisses(const Selector &selector, int step, QObject *root, int limit);

    // What an object shows as its text. For a field, that is what is in it, character for
    // character. For anything else it is its caption as it is drawn: text / title / windowTitle,
    // whichever the class provides, with white space collapsed.
    //
    // What a field shows while it is empty is not its text, but its placeholderText: taken for
    // text, it made a field that nobody had filled read as if somebody had.
    static QString displayText(const QObject *object);

    // Whether an object's text is what a user enters or picks there, rather than a caption. Asked
    // by inheritance, so an application's own subclass of a line edit counts as one.
    static bool isField(const QObject *object);

    // A caption as Qt draws it: an '&' marks the character after it and is not shown itself, so
    // "&Open" is "Open", and "Save && Exit" is "Save & Exit".
    static QString withoutMnemonics(const QString &caption);

    // How something that can be ticked stands, nothing for something that cannot. What `:checked`
    // matches and what object.info reports are this one answer.
    static std::optional<Qt::CheckState> checkState(const QObject *object);

    static bool matchesStep(const QObject *object, const Step &step);

    // Whether one object satisfies a whole selector, rather than searching for the objects that
    // do. The question `:has()` and `object.ancestor` both need: given this object, does it look
    // like what was asked for? A multi-step selector is satisfied when its last step matches the
    // object and the earlier steps match objects above it.
    //
    // `>` between steps of such a selector is treated as plain descendancy: the walk upwards
    // does not track how far each hop went. Single-step selectors -- the normal case for
    // ancestor(), as in ancestor("QDockWidget") -- are unaffected.
    bool matchesSelector(QObject *object, const Selector &want);

    // The children of an object as the tooling should see them: QObject children, plus the
    // visual children Quick keeps outside that hierarchy -- a QQuickWindow's contentItem, and a
    // QQuickItem's childItems(). Public and static because object.tree needs exactly the same
    // walk; when it had its own, widget and Quick trees disagreed about what existed.
    //
    // An item whose visual parent is not its QObject parent is a child of both, so a walk over
    // this reaches it along each path: every walk keeps a set of the objects it has seen.
    static QList<QObject *> visualChildren(QObject *parent);

private:
    static bool matchesType(const QObject *object, const Step &step);
    // What an attribute key reads on an object: `text` and `objectName` are synthetic, anything
    // else is a Qt property.
    static QString attrValue(const QObject *object, const QString &key);
    static bool matchesAttr(const QObject *object, const Attr &attr);
    static bool matchesState(const QObject *object, const QString &state);

    // :has(...) for one candidate. Not static and not part of matchesStep(): it runs a nested
    // find() beneath the candidate, so it needs the engine.
    bool matchesHas(QObject *object, const Step &step);

    // :parent(...) for one candidate, and the recursive walk that backs it.
    bool matchesParent(QObject *object, const Step &step);
    bool matchesParentChain(QObject *object, const Selector &want, int stepIndex);

    QList<QObject *> rootObjects() const;

    ObjectRegistry &m_registry;
    QObject *m_itemView = nullptr;
    QList<QObject *> m_itemWidgets;
};

} // namespace liberaqt
