# Libero defects found by the core census

Problems that look like Libero's own, found while driving it with `test_libero_cores.py` and the
page objects in `libero_ui.py`. They are **recorded here rather than worked around**: the census
classifies the core and moves on, and each entry waits for review.

Measured on Libero SoC 2026.1 (Qt 5.15, MSVC, 32-bit), part `M2S005-1TQ144`, with a license that
carries the base features only (`ACTEL_BASESOC`, `ACTEL_CC_BASEIP` in `C:\FlexLM\License.dat`).

Status values: **open** (not reviewed yet), **license** (a limit of this machine's license, not a
defect), **not a defect**, **reported** (sent to Microchip).

---

## LD-1 CoreCIC 2.3.102: instantiating does nothing, and says nothing

**Status:** license, reviewed. That Libero gives no message at all is all that is left of it.

**The same for** CoreRSDEC 4.1.104 and CoreRSENC 3.6.101: no configurator, no dialog, no Log line
and no component within 60 s. Of the 212 core versions in the vault, these three are the only ones
offered as RTL alone with a configurator that is not there.

**Not the same, and no defect: MIV_ESS 2.0.200.** It was listed here because the census saw nothing
open. Its configurator does open, as a window inside Libero instead of a program of its own, and
the census looked for programs only. It drives that window now, and MIV_ESS passes. (SmartFusion2
MSS 1.1.500 failed the same way: its configurator opens as a design tab inside Libero, which the
census reports as unsupported.)

**Steps:** Catalog > CoreCIC > right-click > *Instantiate in top_sd* > *Create Component* proposes
`CORECIC_C0` > OK.

**Expected:** a configurator opens, or Libero says why it cannot.

**Actual:** the dialog closes and nothing else happens. No configurator process is started, the
Log gets no line, no dialog appears, no component is written, and no instance is placed. Measured
twice: census run `cores_11240` (step `configure`, 60 s with nothing) and a probe (33 s with
nothing).

**Evidence:**

* CoreCIC's description in the vault offers a single HDL license, *RTL* (`U`). CorePCIF and
  CoreAPB3 offer *Obfuscated* (`O`) as well.
* Its vault folder, `C:\Microchip\Common\vault\Components\Actel\DirectCore\CORECIC\2.3.102`, holds
  only `CORECIC.xml` (five files in all). The configurator its description names,
  `tgi/executables/windows/CoreCICConfigurator.exe`, was never unpacked. For comparison, CoreDDS's
  folder holds `CoreDDSConfigurator.exe`, and CoreDDS's configurator does open.

**Census outcome:** `unlicensed`, which does not fail the test. `unlicensed_configurator()` in
`libero_ui.py` reads it from the core's description in the vault.

---

## LD-2 CorePCIF 4.3.102: Libero offers a license switch that then fails

**Status:** license. Libero's offer to fix it does not work.

**Steps:** *Instantiate in top_sd* > Create Component (`COREPCIF_C0`) > OK in the configurator.

**Actual:**

1. Libero immediately puts up a modal **Warning**: *"This design contains IP configured with
   unavailable HDL license(s). You will not be able to generate unless you obtain the proper HDL
   license(s) or change the configuration to an available HDL license. Do you want to change the
   configuration of the IP to use the best available HDL license(s)?"* (Yes / No). Libero waits on
   this modal for as long as it is up; in the first census run, the 120 s wait for the component
   ran out behind it.
2. Answering **Yes** leads to a modal **Error**: *"Unable to generate design "COREPCIF_C0" due to
   errors. Generation of hardware IP core(s) failed."* Meanwhile the Message tab reports
   *"SmartDesign 'COREPCIF_C0' design rules check succeeded"*.

**Evidence:** the configurator's *License:* field defaults to RTL, although the core also offers
Obfuscated. The vault folder `COREPCIF\4.3.102` holds no HDL filesets (five files in all).
`COREPCIF_C0` is left in the project with only `.cxf` and `.sdb`.

**Census outcome:** `unlicensed`, which does not fail the test.

**Same in census run `cores_16836`:** CORETDC 2.0.104, Core429 3.13.100, Core429_APB 3.13.100,
CoreJESD204BRX 3.4.104 and CoreJESD204BTX 3.2.103. Each got the same Warning, and generation
failed after Yes. The same six again in the full run `cores_15704`.

**CORETDC 2.0.104 gives a misleading error:** after Yes, Libero says *"Generator
{ACTEL_FILESET_GeneratorFileSet}/core_gen.tcl could not be found. Verify that core
Actel:DirectCore:CORETDC:2.0.104 is in your IP vault."* The core is in the vault; what is missing
is a license.

---

## LD-3 Libero's memory keeps growing, and it exited twice mid-session

**Status:** open. The exit has been seen twice; the growth every run.

**Memory, full run `cores_15704` (266 Catalog rows, 43.5 min, no exit):** Libero's private
memory went from **252 MB to 1484 MB**. Each core is placed, generated and deleted again, so the
canvas ends every core empty, yet the memory is not given back. For a 32-bit process that is most
of its address space. Repeated in the final run `cores_21156` (36 min): from 253 MB to 1504 MB.

**What happened:** in the first full census run, Libero exited after 15 cores while working on
CoreAXI4SInterconnect 2.0.111. That core passes on its own, and Windows recorded no crash event
(WER) for the exit.

**And again** in the full run of 29 December 2026, on the 101st core of the session, CoreColDet
2.0.101, with 776 MB in use. Its configurator had just written `CORECOLDET_C0_work.ixf`, and
`smartgen.aws`, which comes next, was not written any more. Again there was no crash event, and the
core passed in the Libero started after it. The census records the exit code since then
(`libero_exits`), so a third time will say more. The run of the next day, `cores_204`, went through
all 266 in one session, up to 1526 MB.

**Context:** Libero's private memory grew from about 245 MB to 636 MB over 30 cores in run
`cores_11240`, which completed without an exit. The census relaunches Libero after an exit,
retries the core once, and records Libero's memory after every core (`libero_mb` in the JSON).

---

## LD-5 Chip Oscillators 2.0.101: the default configuration fails its own design rules check

**Status:** not a defect, reviewed. At least one oscillator has to be chosen before OK, and by
default none is.

**Steps:** *Instantiate in top_sd* > Create Component (`OSC_C0`) > OK in "Chip Oscillators
Configurator", leaving every setting at its default.

**Actual:** a modal **Error** appears within about 5 s: *"Design rules check of "OSC_C0" failed.
Check the log window for more information."* Nothing for `OSC_C0` is written under
`component/work`. Measured in census run `cores_1252`. Clock Conditioning Circuitry (CCC), the
core next to it in the Catalog, generates with its defaults.

**Cause:** every oscillator is off by default, so the component has nothing to offer. With "On-chip
25/50 MHz RC Oscillator" and its "Drives FPGA Fabric" ticked it is generated. The Log has no line
about it, so the dialog's text is all that Libero says.

**Census outcome:** `pass`. The census ticks those two (`CHOICES` in `libero_ui.py`).

---

## LD-4 CoreAXI4Interconnect is slow to instantiate

**Status:** open; to be debugged separately. Varies a lot between runs.

| Version | Census run | Seconds for the whole core | Of which instantiating |
|---|---|---|---|
| 3.0.130 | first full run | 50 | not recorded |
| 3.0.130 | `cores_11240` | 78.1 | not recorded |
| 3.0.130 | `cores_15704` (full) | 17.2 | 14.6 |
| 2.2.102 | `cores_11240` | 25.9 | not recorded |
| 2.2.102 | `cores_15704` (full) | 19.2 | 10.3 |

In run `cores_15704` the median passing core took 8.7 s. The slowest were the Mi-V RV32
processors, at 19 to 22 s, almost all of it instantiating. Neither run is slow enough to call a
hang. The two slow runs had just downloaded the core, which may be what made them slow; that is
not yet checked.

---

## LD-6 New Project's device table: the last column carries a carriage return

**Status:** open. Cosmetic as far as a user can see; it shows to anything that reads the data.

Found by `test_libero_widgets.py`, reading Project > New Project > page 2 (device selection)
through the model.

**Steps:** Project > New Project, give any name, Next. Read the part table's headers and rows.

**Expected:** `Advanced Security`, and cell values such as `No`.

**Actual:** the header is `"Advanced Security\r"` and every value in that column ends in `\r`
(`"No\r"`). The other 24 columns are clean. The likeliest cause is a device data file with CRLF
line endings read as if it had LF ones, so the line's last field keeps the CR.

**Evidence:** `partView.to_records()` keys and values, measured on Libero SoC 2026.1,
SmartFusion2 and IGLOO2 families alike.
