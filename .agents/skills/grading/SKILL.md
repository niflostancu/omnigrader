---
name: grading
description: Workflow for marking attendance/grades in course gradebooks (Google Sheets) from handwritten attendance photos. Multiple courses (isc, ep, ...) each with their own config. Use when asked to "mark attendance", "mark lab N", "grade the gradebook", or given attendance sheet photos. Covers gsheet-tool.py, bin/mark_attendance.py, per-course configs, and known pitfalls.
---

# Grading skill (course gradebooks)

When you are asked to mark attendance, first make sure that the user has given you the
correct course name in either upper or lower case (e.g., "ISC" -> `isc`) an activity
name (e.g. `lab03`) to mark and the default grade (if not specified on the handwritten
sheet). Stop and ask for missing details / mistakes found before doing the actual edits!

Before each run, check/create a venv inside `/tmp/grading-venv` and install `requirements.txt`
(from the project's directory).

Only set `asistent` (assistant initials, usually given in upper case) and `interval`
(day-of-week + hour schedule of that activity) when asked by the user (in prompt) and DO NOT
REPLACE EXISTING VALUES INSIDE THE GRADING WORKBOOK FOR THESE COLUMNS (the script actually
checks for this not to occur)!

If the user requests to enter different grades than the default (`10`), make sure to first
decipher that from the (e.g., the grade number may be circled inside the photo next to that
student's name) and properly append that student-specific variable to the attendance converted
text file.

**Multiple courses.** Each course has its own config: `grading_tmp/<course>-config.yaml`
(e.g. `isc-config.yaml`).
Step 1 of every task is picking the right course config from the request (course name 
in the photos/attendance file). Everything else is identical across courses — the tools
are config-driven (sheet id, ranges, column patterns all live in the config).

**Column sets differ per course**: only use columns that exist in that course's catalog
(the tool exits listing available columns if you ask for a missing one).
Check the config's `columnPatterns` / `get_metadata` before set mode.

## Workflow (attendance photos → gradebook)

1. **Pick the course config**: `grading_tmp/<course>-config.yaml`.
2. **Transcribe the photos** into `grading_tmp/attendance/<course>/<course>_labNN_<YYYY-MM-DD>.txt`,
   one student per line: `SURNAME GIVEN... [GROUP]` (e.g. `STOIAN FLORIN-ALEXANDRU 335CC`).
   `#` lines are comments — use them for session headers (`# ISC | Lab 02 | 12.10.26 | 10:00`)
   AND for per-section variables: `# var=value` applies to the lines *below* it (e.g.
   `# interval=Lu 10-12`). Merge all session sheets into one file. Attendance photos live in
   `grading_tmp/attendance/<course>_labNN_<HH>.JPG`.
3. **Dry run** (lab mode for attendance grades):
   ```bash
   /tmp/grading-venv/bin/python bin/mark_attendance.py -c grading_tmp/<course>-config.yaml \
       --lab Lab02 --value 10 --names \
       "grading_tmp/attendance/<course>/<course>_labNN_<date>.txt" --dry-run
   ```
   **Multiple labs in one file:** use `# lab=LabNN` section vars and
   `--lab '${lab}'` — each section's students get their own lab column. Lab mode
   and set mode combine freely (e.g. `--lab '${lab}' --value 10 --set
   'interval=${interval}'`). Keep `# var=value` on its OWN line (the value is
   everything to the end of the line — don't append a session header to it).
4. **Fix the transcription for UNMATCHED lines** (see "Unmatched names"), re-dry-run until N/N.
   _Note_: if very few names match, stop and ask the user for mistaken sheet (for other 
   courses with different set of enrolled people).
5. **Apply** (drop `--dry-run`), then **verify with a fresh fetch** (pitfall #2).

## Tools

- `gsheet/gsheet-tool.py` — low-level Google Sheets CLI. Needs Virtual Env (deps in 
  `requirements.txt`; `make` builds the venv) with the following subcommands:
  - `fetch_data`: fresh fetch + rewrites `.cache.json` (no flag) / `--cached` reads
     the STALE local cache.
  - `get_metadata`: prints the columnMap for the configured ranges. **Lab column 
     letters differ per course and shift over time; always check before assuming**
     (e.g.: ISC 2026: Lab01..Lab12 = cols Q..Z, Lab02 = R).
  - `update --a1 "Catalog!R38" --value "Lab02=10" [--dry-run]`: manual single-cell fix 
     (`[column=]value` form uses the columnMap).
- `bin/mark_attendance.py` — the workhorse: fresh catalog fetch, fuzzy-matches the
  names file (surname-weighted, diacritic-insensitive, group bonus/penalty), reports
  per-line scores + unmatched, batch-writes in one API call.
  `--threshold` (default 0.6). Two modes:
  - lab mode, e.g.: `--lab Lab02 --value 10`;
  - set mode, e.g.: `--set asistent=FS --set 'interval=${interval}'` - write any named
    columns; `${var}` resolves from `# var=value` comment lines, scoped per section.
    Use for per-session values. **Only set columns the course has** (e.g., some have
    no `asistent` → just `--set 'interval=${interval}'`).

## Learned pitfalls / common errors

1. **Unmatched names are usually handwriting misreads, not absent students.** Fix the
   *transcription*, not the threshold. To identify: grep `.cache.json` for the given
   name + group, e.g. `grep -io '[A-Z-]* NICOLAE[^"]*' .cache.json`. Group codes
   (335CC…) are the best disambiguator; a rare given name + close group (331CA vs
   331CD) is enough. Known ISC misreads (handwriting → catalog):
   `CRĂȚIUN`→`CRĂCIUN`, `ANGELOIU`→`ANGHELOIU`, `LICU`→`LICIU`, `TOOSIA`→`TODOSIA`,
   `VÎRNEȘCU`→`VIŞINESCU`, `TOUSEK`→`TOUMEH`, `TOMBA`→`TORNEA`.
2. **Stale cache.** The course's cache file is only rewritten by a *non-cached* `fetch_data`.
   Also: `get_metadata` reads the cache — run `fetch_data` once first.
   After verifying an update, run plain `fetch_data` again and check values —
   `--cached` will happily show pre-update data (this exact check once reported all
   cells empty right after a successful write).
3. **Shell quoting:** `${var}` in `--set` expressions MUST be single-quoted
   (`--set 'interval=${interval}'`) or the shell expands it to empty and you'll
   silently write blank cells — dry-run showing `D=` empty is the tell.
4. **Verify section values in dry-run** — check each line got the right `# var=`
   value (a global-variable bug once made every line inherit the last section's value).
5. **Scores > 1.0 are normal** (0.6·surname + 0.4·given + 0.15 group bonus). Surname
   gate is 0.7 — a 2-letter surname misread can fail the gate even with perfect given
   names, so prefer fixing the transcription.
6. **Only touch requested columns.** `mark_attendance.py` never overwrites columns
   you don't ask for; `examen` etc. are unrelated.
7. **Service-account auth** is configured in each course config — no interactive
   re-auth. Token path: `~/.cache/.gsheets-token.json`.
8. **Cache files are per-course via the config's `cache:` key** (e.g.: 
   `.cache-<course>.json`,) and live **next to the config file** (e.g. inside
   `grading_tmp/`) — both `gsheet-tool.py` CLI and `mark_attendance.py`
   pin the cache to the config dir. Don't grep the wrong one, and keep using each
   course's own config so its own cache is refreshed.
9. **Catalog shapes differ per course.** EP: no `asistent` column, no group data
   filled in (matcher treats empty catalog groups as neutral — don't "fix" it by
   lowering the threshold), email-style usernames, group codes like `342C3`
   (letter+digit; the group regex handles both courses). Verify column availability
   via `get_metadata` per course.
10. **Values read back in the sheet's display format** — writing `10` to a
    number-formatted EP cell comes back as `"10.00"`. Compare numerically when
    verifying, not by exact string.

## Quick reference

```bash
# should be in the correct PWD (with bin/, gsheet/ and requirements.txt)
ls -l

CFG="grading_tmp/<course>-config.yaml"
ATTENDANCE_TXT="grading_tmp/attendance/<course>/<attendance_file>.txt"
/tmp/grading-venv/bin/python gsheet/gsheet-tool.py -c $CFG get_metadata
# lab mode (attendance grade):
/tmp/grading-venv/bin/python bin/mark_attendance.py -c $CFG \
    --lab LabNN --value 10 --names "$ATTENDANCE_TXT" --dry-run
# set mode (arbitrary columns, per-session values via ${var}):
/tmp/grading-venv/bin/python bin/mark_attendance.py -c $CFG \
    --set "asistent=FS" --set 'interval=${interval}' \
    --names "$ATTENDANCE_TXT" --dry-run
```
