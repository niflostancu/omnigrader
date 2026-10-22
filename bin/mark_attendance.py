#!/usr/bin/env python3
"""Mark attendance (or any per-student value) in the gradebook.

Reads the cached catalog (gsheet-tool.py fetch_data), fuzzy-matches a
handwritten/typed name list against the "fullname" column, and writes a
value into the given lab column (e.g. Lab02) for every match.

Usage:
  mark_attendance.py -c grading_tmp/xy-config.yaml \
      --lab Lab02 --value 10 --names grading_tmp/xy_lab2_2026-10-13.txt \
      [--dry-run] [--threshold 0.6]

Names file format: one student per line, "SURNAME GIVE... [GROUP]".
The trailing group (e.g. 335CC) is optional and used as a tie-breaker.
Comment lines of the form '# var=value' set variables usable as ${var}
in --set expressions (e.g. per-session '# interval=Lu 10-12').

Two modes:
  lab mode:  --lab Lab02 --value 10
  set mode:  --set asistent=FS --set 'interval=${interval}'
"""

import argparse
import difflib
import importlib.util
import os
import re
import sys
import unicodedata

PARENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL_PATH = os.path.join(PARENT_DIR, "gsheet", "gsheet-tool.py")


def load_tool():
    """Import gsheet-tool.py (hyphenated filename) as a module."""
    spec = importlib.util.spec_from_file_location("gsheet_tool", TOOL_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def normalize(s):
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower().replace("-", " ")
    return re.sub(r"\s+", " ", s).strip()


def group_of(line):
    # groups look like 335CC or 342C3: 3 digits + section (letter+/-1-digit)
    m = re.search(r"(\d{3}[A-Z][A-Z0-9])\s*$", line.upper())
    return m.group(1) if m else None


def token_coverage(query_tokens, target_tokens):
    """Average of the best fuzzy ratio of each query token vs target tokens."""
    if not query_tokens or not target_tokens:
        return 0.0
    return sum(max(difflib.SequenceMatcher(None, q, t).ratio()
                   for t in target_tokens) for q in query_tokens) / len(query_tokens)


def match_student(name_line, students, surname_gate=0.7):
    """Best (student, score) match, or None.

    Names are written in Romanian order: SURNAME GIVEN... The surname is
    the discriminator (first names like ANDREEA/MARIA are very common)."""
    q = normalize(name_line)
    qgroup = group_of(name_line)
    q_tokens = q.split()
    q_surname, givens = q_tokens[0], q_tokens[1:]
    best = None
    for st in students:
        c_tokens = normalize(st["fullname"]).split()
        c_surname, c_givens = c_tokens[0], c_tokens[1:]
        # surname: allow catalog hyphenated surnames (split on space too)
        surn = max(difflib.SequenceMatcher(None, q_surname, c_surname).ratio(),
                   token_coverage([q_surname], c_tokens))
        if surn < surname_gate:
            continue
        given_sim = token_coverage(givens, c_givens) if givens else 0.8
        score = 0.6 * surn + 0.4 * given_sim
        if qgroup and st["grupa"]:  # some gradebooks have no group data
            score += 0.15 if st["grupa"] == qgroup else -0.3
        if best is None or score > best[1]:
            best = (st, score)
    return best


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-c", "--config", required=True)
    ap.add_argument("--lab", help="lab column header, e.g. Lab02 (lab mode)")
    ap.add_argument("--value", help="value to write (lab mode), e.g. 10")
    ap.add_argument("--set", action="append", default=[], metavar="COL=EXPR",
                    help="set a named column; EXPR may use ${var} from '# var=value' comment lines (repeatable)")
    ap.add_argument("--names", required=True, help="file with one name per line")
    ap.add_argument("--threshold", type=float, default=0.6,
                    help="minimum similarity to auto-match (default 0.6)")
    ap.add_argument("--dry-run", "-n", action="store_true")
    args = ap.parse_args()

    tool = load_tool()
    cfg_path = os.path.expanduser(args.config)
    with open(cfg_path) as f:
        config = __import__("yaml").safe_load(f)
    sheetsCfg = config["google_sheets"]
    # pin cache next to the config file (same as gsheet-tool.py CLI)
    cfg_dir = os.path.dirname(os.path.abspath(cfg_path))
    sheetsCfg["cache"] = os.path.join(cfg_dir, sheetsCfg.get("cache", ".cache.json"))
    data = tool.fetch_data(sheetsCfg, tool.auth_credentials(config["google_auth"]))

    if not (args.set or (args.lab and args.value)):
        sys.exit("provide --lab/--value (lab mode) and/or --set COL=EXPR (set mode)")

    # locate target column(s)
    meta = data["meta"][sheetsCfg["sheetRanges"][0].split("!")[0]]
    col_map = meta["columnMap"]
    start_col = meta["obj"][1][0]

    def col_letter(col_name):
        if col_name not in col_map:
            sys.exit(f"Column {col_name!r} not found. Available: {sorted(col_map)}")
        return tool.column_idx_to_letter(
            tool.column_letter_to_idx(start_col) + col_map[col_name])

    set_cols = []  # (col_name, letter, expr)
    for spec in args.set:
        col, expr = spec.split("=", 1)
        set_cols.append((col, col_letter(col), expr))

    def resolve(expr, line_vars, line):
        """Substitute ${var} from line_vars; None if a var is missing."""
        for var in re.findall(r"\$\{(\w+)\}", expr):
            if var not in line_vars:
                failed_vars.append((line, var))
                return None
            expr = expr.replace("${" + var + "}", line_vars[var])
        return expr

    students = [
        {**tool.remap_row(obj["row"], data["meta"][obj["parent_sheet"]]["columnMap"]),
         "parent_sheet": obj["parent_sheet"], "row_num": obj["row_num"]}
        for obj in data["values"]]

    # read names file; '# var=value' comment lines set variables that
    # apply to the lines *below* them (snapshot per line, not global)
    variables, name_lines = {}, []
    with open(args.names) as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                vm = re.match(r"^#\s*([A-Za-z_]\w*)=(.+)$", line)
                if vm:
                    variables[vm.group(1)] = vm.group(2).strip()
                continue
            name_lines.append((line, dict(variables)))

    data_map = {}
    matches, unmatched, failed_vars, kept = [], [], [], []
    for line, line_vars in name_lines:
        m = match_student(line, students)
        if not m or m[1] < args.threshold:
            unmatched.append((line, m and round(m[1], 2)))
            continue
        st, score = m
        # resolve lab + set values (may depend on section variables)
        cells = []
        if args.lab:
            lab = resolve(args.lab, line_vars, line)
            if lab is None:
                continue
            letter = col_letter(lab)
            a1 = f"{st['parent_sheet']}!{letter}{st['row_num']}"
            data_map[a1] = [[args.value]]
            cells.append(f"{lab}={args.value}")
        for col, letter, expr in set_cols:
            val = resolve(expr, line_vars, line)
            if val is None:
                break
            # non-grade columns: never replace an existing value in the workbook
            cur = st.get(col)
            cur = str(cur).strip() if cur is not None else ""
            if cur and cur != val.strip():
                kept.append((line, st["username"], col, cur, val))
                cells.append(f"{col}={(cur)} kept)")
                continue
            a1 = f"{st['parent_sheet']}!{letter}{st['row_num']}"
            data_map[a1] = [[val]]
            cells.append(f"{col}={val}")
        if len(cells) < (1 if args.lab else len(set_cols)):
            continue
        matches.append((line, st, round(score, 2), ", ".join(cells)))

    print(f"Matched {len(matches)}/{len(name_lines)}")
    for line, st, score, label in matches:
        print(f"  OK  {st['parent_sheet']}!A{st['row_num']}  {label}  "
              f"{st['username']} ({st['fullname']}, {st['grupa']}) <- {line}  [{score}]")
    for line, var in failed_vars:
        print(f"  !!  MISSING VAR ${var}: {line} (skipped)")
    for line, user, col, cur, new in kept:
        print(f"  --  KEPT {col}={cur!r} for {user} ({line}): "
              f"existing value not replaced by {new!r}")
    for line, score in unmatched:
        print(f"  ??  UNMATCHED: {line}" + (f"  [best {score}]" if score else ""))
    if unmatched:
        print("Unmatched students above were SKIPPED.", file=sys.stderr)
    if args.dry_run:
        print("Dry run: no changes written.")
        return
    if data_map:
        tool.update_spreadsheet(
            tool.auth_credentials(config["google_auth"]),
            sheetsCfg["id"], data_map)
        what = (f"{args.value!r} to {args.lab}" if args.lab
                else ", ".join(s.split("=", 1)[0] for s in args.set))
        print(f"Wrote {what} to {len(data_map)} cells.")
    else:
        print("Nothing to write.")


if __name__ == "__main__":
    main()
