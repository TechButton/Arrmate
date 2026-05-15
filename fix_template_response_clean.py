"""
Fix Starlette TemplateResponse API migration.

Old API (pre-0.36):
    templates.TemplateResponse("template.html", {"request": request, "key": val}, status_code=N)

New API (0.36+):
    templates.TemplateResponse(request, "template.html", {"key": val}, status_code=N)

Strategy: scan for TemplateResponse( calls, use brace/paren tracking to extract
the full call, then reconstruct it correctly.
"""
import re

FILEPATH = '/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py'

with open(FILEPATH, 'r') as f:
    src = f.read()

TR_RE = re.compile(r'templates\.TemplateResponse\(')

def find_matching_paren(s, start):
    """Find the closing ) for the ( at position start."""
    depth = 0
    i = start
    in_str = False
    str_char = None
    while i < len(s):
        c = s[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == str_char:
                in_str = False
        else:
            if c in ('"', "'"):
                # Check for triple-quote
                if s[i:i+3] in ('"""', "'''"):
                    str_char = s[i:i+3]
                    in_str = True
                    i += 3
                    continue
                in_str = True
                str_char = c
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1

def parse_tr_args(inner):
    """
    Parse the arguments inside TemplateResponse(...).
    Returns list of (start, end) spans of top-level comma-separated args.
    """
    args = []
    depth_p = 0
    depth_b = 0
    in_str = False
    str_char = None
    start = 0
    i = 0
    while i < len(inner):
        c = inner[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if str_char in ('"""', "'''"):
                if inner[i:i+3] == str_char:
                    in_str = False
                    i += 3
                    continue
            elif c == str_char:
                in_str = False
        else:
            if inner[i:i+3] in ('"""', "'''"):
                in_str = True
                str_char = inner[i:i+3]
                i += 3
                continue
            elif c in ('"', "'"):
                in_str = True
                str_char = c
            elif c in ('(', '['):
                depth_p += 1
            elif c in (')', ']'):
                depth_p -= 1
            elif c == '{':
                depth_b += 1
            elif c == '}':
                depth_b -= 1
            elif c == ',' and depth_p == 0 and depth_b == 0:
                args.append(inner[start:i].strip())
                start = i + 1
        i += 1
    last = inner[start:].strip()
    if last:
        args.append(last)
    return args

def get_leading_whitespace(s, pos):
    """Get the whitespace at the start of the line containing pos."""
    line_start = s.rfind('\n', 0, pos) + 1
    line = s[line_start:pos]
    return len(line) - len(line.lstrip())

output = []
last = 0
fixed = 0

for m in TR_RE.finditer(src):
    call_start = m.start()
    paren_open = m.end() - 1  # position of '('

    paren_close = find_matching_paren(src, paren_open)
    if paren_close == -1:
        continue

    inner = src[paren_open + 1:paren_close]
    args = parse_tr_args(inner)

    if len(args) < 2:
        continue

    first_arg = args[0].strip()
    # Already using new API if first arg is 'request'
    if first_arg == 'request':
        continue

    # Check second arg is a dict containing "request": request
    second_arg = args[1].strip()
    if not (second_arg.startswith('{') and '"request": request' in second_arg):
        continue

    # Remove "request": request, from the dict
    new_dict = re.sub(r'"request"\s*:\s*request\s*,\s*', '', second_arg, count=1)
    # Clean up empty dict cases: { } -> {}
    new_dict = re.sub(r'\{\s*\}', '{}', new_dict)

    # Determine base indentation from the call site
    indent = ' ' * get_leading_whitespace(src, call_start)
    inner_indent = indent + '    '

    # Build new args list: request, "template", dict, ...rest
    new_args = ['request', first_arg, new_dict] + args[2:]

    # Reconstruct call - preserve original multiline style
    original = src[call_start:paren_close + 1]
    if '\n' in inner:
        # Multiline: put each arg on its own line
        args_str = (',\n' + inner_indent).join(new_args)
        new_call = f'templates.TemplateResponse(\n{inner_indent}{args_str},\n{indent})'
    else:
        new_call = f'templates.TemplateResponse({", ".join(new_args)})'

    output.append(src[last:call_start])
    output.append(new_call)
    last = paren_close + 1
    fixed += 1

output.append(src[last:])
result = ''.join(output)

remaining = result.count('"request": request')
print(f"Fixed: {fixed}")
print(f"Remaining 'request': request: {remaining}")

# Sanity check: no double commas introduced
double_comma = result.count(',,')
print(f"Double commas: {double_comma}")

with open(FILEPATH, 'w') as f:
    f.write(result)
print("Written.")
