import re

with open('/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py', 'r') as f:
    content = f.read()

# Handle inline single-line dict format:
# templates.TemplateResponse(
#     "template.html",
#     {"request": request, ...rest...},
#     optional status_code=xxx
# )
pattern = re.compile(
    r'(templates\.TemplateResponse\(\s*\n(\s*)"([\w/.\-]+)",\s*\n\s*)\{"request"\s*:\s*request\s*,\s*([\s\S]*?)\}(\s*(?:,\s*status_code\s*=\s*\d+)?\s*\))'
)

def replacer(m):
    prefix = m.group(1)       # "templates.TemplateResponse(\n    "template.html",\n    "
    indent = m.group(2)       # indentation
    template_name = m.group(3)
    rest = m.group(4).strip()  # rest of context after "request": request,
    suffix = m.group(5)        # closing },\n)

    # Remove leading comma from rest if present
    rest = rest.lstrip(', \n')

    new_dict = f'{{{rest}}}' if rest else '{}'

    return (
        f'{indent}    templates.TemplateResponse(\n'
        f'{indent}        request,\n'
        f'{indent}        "{template_name}",\n'
        f'{indent}        {new_dict},{suffix}'
    )

new_content = pattern.sub(replacer, content)
fixed = content.count('"request": request') - new_content.count('"request": request')
print(f"Fixed: {fixed}")
print(f"Remaining: {new_content.count('\"request\": request')}")

with open('/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py', 'w') as f:
    f.write(new_content)
print("Done.")
