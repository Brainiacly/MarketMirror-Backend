# /marketmirror/operations/backup_view.py
"""Read a mysqldump backup file into tables an administrator can look at, without loading it into MySQL.

Sign-in secrets never leave the file: the administrator, recovery-code and session tables show their row counts and
column names only, and any column whose name looks like a password, secret, token, key or hash is masked in every table.
"""
import re

HIDDEN_TABLES = {'admins', 'recovery_codes', 'admin_sessions'}
MASK = re.compile(r'(password|secret|token|csrf|hash|_key$|^key_|api_key)', re.I)
CREATE = re.compile(r'^CREATE TABLE `([^`]+)` \(')
COLUMN = re.compile(r'^\s+`([^`]+)`\s')
INSERT = re.compile(r'^INSERT INTO `([^`]+)`(?: \(([^)]*)\))? VALUES ')
SHOWN = '•••'


def values(text):
    """The rows in the VALUES part of one INSERT statement, as lists of Python values (None for NULL)."""
    rows, row, i, n = [], None, 0, len(text)
    while i < n:
        ch = text[i]
        if row is None:
            if ch == '(':
                row = []
            i += 1
            continue
        if ch in ' ,':
            i += 1
            continue
        if ch == ')':
            rows.append(row)
            row = None
            i += 1
            continue
        if text.startswith('_binary ', i):
            i += 8
            continue
        if ch == "'":
            i += 1
            out = []
            while i < n:
                c = text[i]
                if c == '\\' and i + 1 < n:
                    out.append({'n': '\n', 'r': '\r', 't': '\t', '0': '\0', 'Z': '\x1a'}.get(text[i + 1], text[i + 1]))
                    i += 2
                    continue
                if c == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                out.append(c)
                i += 1
            row.append(''.join(out))
            continue
        j = i
        while j < n and text[j] not in ',)':
            j += 1
        token = text[i:j].strip()
        row.append(None if token.upper() == 'NULL' else token)
        i = j
    return rows


def read(path, keep=100):
    """Every table in the dump, in file order: {'name', 'columns', 'count', 'rows' (first `keep`), 'hidden'}."""
    tables, order, current = {}, [], None
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            found = CREATE.match(line)
            if found:
                current = found.group(1)
                if current not in tables:
                    order.append(current)
                tables[current] = {'name': current, 'columns': [], 'count': 0, 'rows': [], 'hidden': current in HIDDEN_TABLES}
                continue
            if current and tables[current]['columns'] is not None and line.startswith(')'):
                current = None
                continue
            if current:
                col = COLUMN.match(line)
                if col:
                    tables[current]['columns'].append(col.group(1))
                continue
            found = INSERT.match(line)
            if found:
                name = found.group(1)
                if name not in tables:
                    order.append(name)
                    tables[name] = {'name': name, 'columns': [c.strip(' `') for c in (found.group(2) or '').split(',') if c.strip()], 'count': 0, 'rows': [],
                                    'hidden': name in HIDDEN_TABLES}
                table = tables[name]
                rows = values(line[found.end():].rstrip().rstrip(';'))
                table['count'] += len(rows)
                if not table['hidden']:
                    room = keep - len(table['rows'])
                    if room > 0:
                        table['rows'].extend(rows[:room])
    for table in tables.values():
        masked = [bool(MASK.search(c)) for c in table['columns']]
        table['masked'] = [c for c, m in zip(table['columns'], masked) if m]
        table['rows'] = [[SHOWN if i < len(masked) and masked[i] and v is not None else v for i, v in enumerate(r)] for r in table['rows']]
    return [tables[name] for name in order]


def summary(path):
    """The header lines mysqldump writes: server, database and when the dump completed."""
    head = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for _ in range(12):
            line = f.readline()
            if not line:
                break
            if line.startswith('-- ') and any(w in line for w in ('Host:', 'Server version', 'MySQL dump', 'MariaDB dump')):
                head.append(line[3:].strip())
    with open(path, 'rb') as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 400))
        tail = f.read().decode('utf-8', errors='replace')
    done = re.search(r'Dump completed on (.+)', tail)
    return {'header': head, 'completed': done.group(1).strip() if done else None}
