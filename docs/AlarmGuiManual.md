# IAS Alarm GUI — User Manual

## 1. What is the Alarm GUI?

`iasAlarmGui` is a desktop application (built with PySide6) that displays the
alarms of an IAS (Integrated Alarm System). It connects to the IAS **BSDB**
(the Kafka-based alarm database) and shows, in real time, every alarm that is
emitted.

With the Alarm GUI you can:

- See the **active** alarms (open at startup) and the **shelved** alarms
  in two tabs.
- Inspect the **details** of any alarm (state, acknowledgement, priority,
  validity, the IASIO that raised it, and its dependencies).
- **Acknowledge** alarms (mark them as handled, with a comment).
- **Shelve** an alarm (hide it from the active table for a set period) and
  **unshelve** it (bring it back).
- **Sort** the tables by any column, or restore the built-in default order.
- **Search** for an alarm by a string (or regular expression) across all
  columns, and jump to the next / previous match.
- **Pause** the table updates, and optionally **auto-remove** alarms that have
  cleared and been acknowledged.

The GUI is a *client* of the IAS: it only reads alarms and sends acknowledge
commands. It does not change the state of the alarms themselves.

---

## 2. Starting and stopping the GUI

### 2.1 Start

Run `iasAlarmGui` (from `$IAS_ROOT/bin` after the `ias-bash-profile` is sourced).
By default it tries to connect to the BSDB automatically if a broker URL is
known (from the CDB or from the environment).

Example:

```
source $IAS_ROOT/bin/ias-bash-profile
iasAlarmGui
```

### 2.2 Command-line options

| Option | Meaning |
|---|---|
| `-j <folder>`, `--jCdb <folder>` | Parent folder of the IAS CDB. Used to look up the BSDB URL and the alarm tags. |
| `-b <server:port,...>`, `--bsdburl <server:port,...>` | The BSDB (Kafka) brokers, e.g. `host1:9092,host2:9092`. |
| `-f <sec>`, `--hbfrequency <sec>` | Heartbeat frequency in seconds. `0` disables heartbeats. Default comes from the CDB or the built-in default. |
| `-n`, `--donotconnect` | Do **not** connect to the BSDB automatically at startup. You can connect later from the menu. |
| `-l <level>`, `--loglevel <level>` | Console log level: `debug`, `info`, `warning`, `error`, `critical`. Default `info`. (A full `debug` log is always written to the log file.) |
| `-h`, `--help` | Show the help. |
| `-v`, `--version` | Show the version. |

Example, starting without auto-connect and with a debug console log:

```
iasAlarmGui --jCdb /path/to/cdb --donotconnect --loglevel debug
```

### 2.3 Stop

Close the main window. A **"Disconnecting from IAS…"** progress dialog is shown
while the GUI disconnects from the BSDB; the window closes once the
disconnection completes.

---

## 3. The main window layout

```
+------------------------------------------------------------------+
|  File   View   Help              [Pause] [Remove cleared] [Search]|  <- menu bar + toolbar
+------------------------------------------------------------------+
|  [ Active | Shelved ]                                           |  <- tabs
|  +----------------------------------+  +-----------------------+ |
|  |  !  v  D  ~  Identifier          |  | Alarm details         | |
|  |  !  v  D  ~  someAlarmId  (row)  |  | ID: ...               | |
|  |  ...                             |  | Set: ...  Ack: ...    | |
|  |  (alarm table)                   |  | Priority: ...         | |
|  |                                  |  | ...                   | |
|  |                                  |  |   [Ack]   [Clear]     | |
|  +----------------------------------+  +-----------------------+ |
+------------------------------------------------------------------+
|  Active: 3   Shelved: 1        [heart icon]                     |  <- status bar
+------------------------------------------------------------------+
```

- **Menu bar**: File, View, Help (see sections 4–6).
- **Toolbar**: *Pause*, *Remove cleared* (checkable) and *Search* (section 7).
- **Tabs**: **Active** and **Shelved** (section 8).
- **Alarm table** (left of each tab): the list of alarms (section 9).
- **Alarm details** panel (right of each tab): the fields of the selected alarm
  (section 10).
- **Status bar**: the number of active and shelved alarms, and a connection
  indicator (section 11).

---

## 4. File menu

| Item | What it does |
|---|---|
| **Connect…** | Opens the *Connect to IAS* dialog (section 12). Enabled only when not connected. |
| **Disconnect** | Disconnects from the BSDB (alarms stop updating). Enabled only when connected. |
| **Exit** | Closes the GUI (same as closing the window). |

---

## 5. View menu

| Item | What it does |
|---|---|
| **Clear alarm details** | Clears the content of **both** the active and the shelved alarm-details text editors (section 10.3). |
| **Restore table sort** | Restores the **default** sort order of **both** tables, undoing any column sort you chose by clicking a header (section 9.4). |
| **Search** (Ctrl+F) | Opens the *Search* dialog (section 15). |

---

## 6. Help menu

| Item | What it does |
|---|---|
| **About** | Shows information about IAS and the Alarm GUI (license, links, icon credits). |

---

## 7. Toolbar

### 7.1 Pause (checkable)

- **Unchecked (default):** alarms are shown as they arrive (batched about once
  per second).
- **Checked (paused):** the tables stop updating. New alarms are buffered in the
  background. When you uncheck it, the buffered alarms are flushed into the
  table at once.

Use *Pause* to freeze the display while you inspect a large set of alarms.

### 7.2 Remove cleared (checkable)

- **Unchecked (default):** cleared alarms stay in the active table.
- **Checked:** alarms that are **cleared and acknowledged** are automatically
  removed from the active table (as soon as their update arrives).

### 7.3 Search

Opens the *Search* dialog (section 15). The same dialog can be opened from
**View → Search** or by pressing **Ctrl+F**.

---

## 8. The Active and Shelved tabs

- **Active tab** — alarms that are currently in the "active" state (not
  shelved).
- **Shelved tab** — alarms that you have *shelved* (temporarily hidden). They
  show an extra **Remaining** column with the time left before they are
  automatically unshelved.

An alarm moves from the Active tab to the Shelved tab when you shelve it, and
back when it is unshelved (manually or when its shelve time expires).

---

## 9. The alarm table

Each row is one alarm. The columns are:

| Column | Header | Meaning (icon / tooltip) |
|---|---|---|
| State | `!` | **SET** or **CLEAR** (UNSET). Shown as an icon; tooltip `SET`/`UNSET`. |
| Ack | `✓` | **ACK**nowledged or **UN**acknowledged. Shown as an icon; tooltip `ACK`/`UNACK`. |
| Validity | `◈` | Alarm validity: **GOOD** (reliable) or **BAD** (unreliable). Icon; tooltip `GOOD`/`BAD`. |
| Priority | `⚑` | Priority shown as repeated bars: `▭` (LOW) up to `▭▭▭▭` (CRITICAL). Tooltip `LOW`/`MEDIUM`/`HIGH`/`CRITICAL`. |
| Identifier | `Identifier` | The alarm's IASIO tag (from the CDB) or, if no tag is available, the alarm ID. |
| Remaining | `Remaining` | *(Shelved tab only.)* Time left before the alarm is unshelved, as `HH:MM:SS`. Counts down every second. |

### 9.1 Row colour (Active tab)

The row background encodes the alarm state and priority:

| Row background | Meaning |
|---|---|
| Dark red | SET, CRITICAL |
| Red | SET, HIGH |
| Orange | SET, MEDIUM |
| Yellow | SET, LOW |
| Dark sea green | CLEAR, not yet acknowledged |
| Green | CLEAR and acknowledged |

(Only the Identifier column is coloured; the icon columns are left uncoloured.)

### 9.2 Selecting an alarm

**Click** a row (left button) to select it. The selected alarm's fields are
shown in the **Alarm details** panel on the right (section 10).

### 9.3 Context menu (right-click a row)

**Right-click** a row to open a popup menu:

- **Active tab:**
  - **Acknowledge** — opens the *Acknowledge alarm* dialog (section 13). Enabled
    only if the alarm is not already acknowledged **and** the GUI is connected.
  - **Shelve** — opens the *Shelve alarm* dialog (section 14).
- **Shelved tab:**
  - **Unshelve** — brings the alarm back to the active table immediately.

### 9.4 Sorting the table

#### Default order (at startup)

- **Active table:** top to bottom: `SET/UNACK`, `SET/ACK`, `CLEAR/UNACK`,
  `CLEAR/ACK`; within each group by priority `CRITICAL, HIGH, MEDIUM, LOW`.
- **Shelved table:** the alarm with the **lowest remaining shelve time** on top
  (it moves up as time passes).

#### Sorting by a column

**Click a column header** to sort the table by that column:

- The first click sorts **ascending** (for each column, "worst / most severe"
  first — e.g. clicking *State* puts SET rows on top; *Priority* puts CRITICAL
  on top; *Validity* puts BAD on top).
- Clicking the **same header again** reverses the direction (descending).
- Clicking a **different header** sorts by that column.
- The two tables **stay in sync**: a header click on one table applies the same
  column sort to the other.
- A small **sort indicator** (arrow) appears on the sorted header.

#### Restoring the default order

Use **View → Restore table sort** to bring **both** tables back to the default
order (section 9.4 "Default order") and hide the sort indicator.

---

## 10. The alarm details panel

The details panel (right side of each tab) is a read-only text area titled
**"Alarm details"**. It shows the fields of the alarm currently selected in the
table of the same tab:

- **Display Tag / Tag** — the IASIO tag (when the CDB is available).
- **ID** — the alarm ID.
- **Set** — `True`/`False` (whether the alarm is set).
- **Ack** — `True`/`False` (whether it is acknowledged).
- **Priority** — the priority.
- **Validity** — the alarm validity.
- **Mode** — the IAS mode.
- **Type** — the IAS value type (ALARM).
- **Short Desc / Doc URL / Template ID / Can Shelve / Auto Ack / Sound /
  Emails** — IASIO attributes, when available from the CDB.
- **FRID** — the alarm's full running ID.
- **Dependencies** — the full running IDs of the alarms it depends on.

### 10.1 Ack button (Active tab)

The **Ack** button opens the *Acknowledge alarm* dialog (section 13) for the
alarm currently shown in the details. It is **enabled only when the displayed
alarm is UNACK** (not yet acknowledged); it is disabled if no alarm is shown or
the alarm is already acknowledged.

### 10.2 Clear button (Active tab)

The **Clear** button empties the active details editor. It is **enabled only
when the editor is not empty**.

### 10.3 Clearing the details

There are three ways to clear the details:

- The **Clear** button (Active tab) — clears only the active editor.
- Right-click in the details editor → **Clear alarm details** — clears that
  editor.
- **View → Clear alarm details** — clears **both** the active and the shelved
  editors.

---

## 11. The status bar

- **`Active: N`** — the number of alarms in the active table.
- **`Shelved: N`** — the number of shelved alarms.
- **Heart icon** — blinks (filled / empty) when the GUI is connected to the BSDB.
  When not connected it stays empty. The tooltip says *Connected to BSDB* / *Not connected to BSDB*.

---

## 12. The Connect to IAS dialog (File → Connect…)

The dialog shows a text field with the BSDB (Kafka) brokers.

- **Fetch from CDB** — opens a folder picker; select the CDB parent folder and
  the brokers are read from the CDB (`ias.yaml`/`ias.json`) and filled in.
- The **OK** button is enabled only when the field contains a valid broker
  string in the form `server:port, server:port, ...`.
- Press **OK** to connect, **Cancel** to close without connecting.

After a successful connection the *Connect…* menu item is disabled and
*Disconnect* is enabled, and the heart icon in the status bar starts blinking.

---

## 13. Acknowledging an alarm

You can acknowledge an alarm from two places:

- Right-click the alarm row → **Acknowledge** (Active tab).
- The **Ack** button in the active details panel (when the displayed alarm is
  UNACK).

Both open the **Acknowledge alarm** dialog, which shows:

- The alarm ID (read-only).
- The list of **dependent alarms** (the alarms this alarm depends on), when any.
- A **comment** text field.

The **OK** button is enabled only once you have typed a comment. Press **OK** to
send the acknowledge command to the Supervisor (in a background thread); the
dialog closes. The alarm's Ack column then shows it as acknowledged (✓) once the
state update arrives.

> Acknowledging is only possible while the GUI is **connected** to the IAS.

---

## 14. Shelving and unshelving an alarm

### 14.1 Shelve (Active tab)

Right-click an alarm row → **Shelve** to open the **Shelve alarm** dialog:

- It shows the alarm ID.
- Enter a **shelve time** (hours : minutes : seconds). The alarm is hidden from
  the active table and moved to the **Shelved** tab for that duration.
- A shelve time of zero is ignored.

### 14.2 Unshelve (Shelved tab)

Right-click a shelved alarm row → **Unshelve** to bring it back to the active
table immediately.

Shelved alarms are also unshelved **automatically** when their remaining time
reaches zero (watch the **Remaining** column count down).

---

## 15. The Search dialog

The **Search** dialog lets you find an alarm by a string (or a regular
expression) across all the columns of the currently visible tab. Open it from
the toolbar **Search** button, **View → Search**, or **Ctrl+F**.

```
+----------------------------------+
|  [ ] RegExp                       |
|  [ search string              ]  |
|  [Prev (Shift+F3)]  [Next (F3)]  |
+----------------------------------+
```

### 15.1 How it works

- Type a string in the search field and press **Enter** (or the **Next**
  button). The dialog searches all rows and columns of the **currently
  visible tab** (Active or Shelved) for the string. The first matching row
  is **selected** and **scrolled into view**. The alarm details panel on the
  right updates to show the matched alarm.
- Press **Next** (or **F3**) to find the **next** match after the current
  selection. Press **Prev** (or **Shift+F3**) to find the **previous**
  match. Both **wrap around**: after the last row the search continues from
  the first, and vice versa.
- The search operates on the **displayed text** of each column:

  | Column | Searched text |
  |---|---|
  | State | `SET` or `CLEAR` |
  | Ack | `ACK` or `UNACK` |
  | Validity | `GOOD` or `BAD` |
  | Priority | `LOW`, `MEDIUM`, `HIGH`, `CRITICAL` |
  | Identifier | the alarm's IASIO tag (or ID) |
  | Remaining | *(excluded — not searched)* |

- The **Remaining** column (Shelved tab) is **not** searched, because it is a
  live-updating countdown.

### 15.2 Plain search vs RegExp

- **RegExp unchecked (default):** the search string is a **case-insensitive
  substring** match. Typing `set` finds all `SET` alarms; typing `pdu` finds
  any alarm whose identifier contains `pdu`.
- **RegExp checked:** the search string is interpreted as a **Python regular
  expression** and matched with `re.search()`. The match is **case-sensitive**
  (use `[Ss]` or `(?i)` for case-insensitive regex). A malformed regex simply
  finds no match (no error dialog).

  Example: `.*8.` matches any identifier that contains an `8` with at least
  one character after it (e.g. `alarm8b`, `unit-800`).

### 15.3 Keyboard shortcuts

| Key | Action |
|---|---|
| **Ctrl+F** | Open the Search dialog |
| **Enter** (in the search field) | Next match (forward) |
| **F3** | Next match (forward) |
| **Shift+F3** | Previous match (backward) |

The F3 / Shift+F3 shortcuts work even when the table (not the dialog) has
focus. They are inactive when the dialog is closed.

### 15.4 Notes

- The dialog is **non-modal**: you can interact with the table (select rows,
  right-click, etc.) while the search dialog is open.
- The search operates on the **currently visible tab**. If you switch from
  Active to Shelved (or vice versa) while the dialog is open, the next search
  targets the newly visible tab.
- Selecting a match updates the **Alarm details** panel and the **Ack** /
  **Clear** button state (Active tab), as if you had clicked the row.
- The search does **not** hide or filter rows: all alarms remain visible,
  only the selection moves.

---

## 16. Typical workflow

1. Start the GUI (it connects automatically, or use **File → Connect…**).
2. Watch the **Active** tab; the most important (SET, CRITICAL, UNACK) alarms
   are on top by default.
3. **Click** an alarm to read its details on the right, or use
   **Ctrl+F** / **Search** to find an alarm by name, state, priority, etc.
   (section 15).
4. **Acknowledge** it (row right-click → Acknowledge, or the **Ack** button)
   with a comment.
5. If you need to defer an alarm, **Shelve** it for a period; it moves to the
   **Shelved** tab and returns automatically (or via **Unshelve**).
6. Use **View → Restore table sort** to get back the default ordering, and
   **View → Clear alarm details** to clear the details.
7. Use the **Pause** / **Remove cleared** toolbar actions as needed.
8. Close the window to disconnect and exit.

---

## 17. Troubleshooting

| Symptom | What to check |
|---|---|
| Heart icon not blinking / "Not connected to BSDB" | The GUI is not connected. Check the broker URL (**File → Connect…**) and that the CDB path is correct. |
| No alarm tags / no "Display Tag" in the details | The CDB is not available or could not be read (the alarm ID is shown instead of the tag). Pass `--jCdb <folder>`. |
| *Acknowledge* / *Ack* button disabled | The alarm is already acknowledged, or the GUI is not connected. |
| *Clear* button disabled | The details editor is empty. |
| Tables look "frozen" | *Pause* is checked. Uncheck it to resume. |
| Nothing happens on startup | You started with `--donotconnect`, or no BSDB URL is known. Use **File → Connect…**. |
| Search finds no match | Check that the search string is not empty. With **RegExp** checked, the match is case-sensitive (use `(?i)` for case-insensitive). A malformed regex silently finds no match. The **Remaining** column is not searched. |
| F3 / Shift+F3 do nothing | The Search dialog is closed. Open it first (**Ctrl+F**). |

Consult the log file (always written at `debug` level) for connection errors and
details of acknowledge/shelve operations.
