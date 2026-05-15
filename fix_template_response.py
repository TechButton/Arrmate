import re

with open('/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py', 'r') as f:
    content = f.read()

result = []
i = 0
fixed = 0

while i < len(content):
    m = re.search(
        r'templates\.TemplateResponse\(\s*\n(\s*)"([\w/.\-]+)",\s*\n\s*\{\s*\n\s*"request"\s*:\s*request\s*,',
        content[i:]
    )
    if not m:
        result.append(content[i:])
        break

    abs_start = i + m.start()
    indent = m.group(1)
    template_name = m.group(2)

    # Find the opening paren of TemplateResponse(
    call_start = abs_start + content[abs_start:].index('(')
    pos = call_start + 1
    paren_depth = 1
    brace_depth = 0
    in_string = False
    string_char = None

    while pos < len(content) and paren_depth > 0:
        c = content[pos]
        if in_string:
            if c == "\\":
                pos += 2
                continue
            if c == string_char:
                in_string = False
        else:
            if c in ('"', "'"):
                in_string = True
                string_char = c
            elif c == '{':
                brace_depth += 1
            elif c == '}':
                brace_depth -= 1
            elif c == '(' and brace_depth == 0:
                paren_depth += 1
            elif c == ')' and brace_depth == 0:
                paren_depth -= 1
        pos += 1

    full_call = content[call_start:pos]

    # Find opening brace of context dict
    brace_open = full_call.index('{')
    context_part = full_call[brace_open:]

    # Remove "request": request, line from context
    context_part = re.sub(r'\n\s*"request"\s*:\s*request\s*,', '', context_part, count=1)

    # Add everything before this call
    result.append(content[i:abs_start])

    # Build new call
    prefix = content[abs_start:call_start + 1]  # "templates.TemplateResponse("
    new_call = (
        f'{prefix}\n'
        f'{indent}    request,\n'
        f'{indent}    "{template_name}",\n'
        f'{indent}    {context_part.lstrip()}'
    )
    result.append(new_call)
    fixed += 1
    i = pos

new_content = ''.join(result)
print(f"Fixed: {fixed}")
print(f"Remaining 'request': request: {new_content.count('\"request\": request')}")

with open('/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py', 'w') as f:
    f.write(new_content)
print("Done.")
