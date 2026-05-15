import re

with open('/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py', 'r') as f:
    content = f.read()

# Handle inline single-line dict with status_code on separate line:
# templates.TemplateResponse(
#     "template.html",
#     {"request": request, ...rest...},
#     status_code=xxx,
# )
# Also handles no status_code.

pattern = re.compile(
    r'( *)(templates\.TemplateResponse\(\s*\n\s*"([\w/.\-]+)",\s*\n\s*)\{"request"\s*:\s*request\s*,\s*([\s\S]*?)\}([\s\S]*?\))'
)

def replacer(m):
    base_indent = m.group(1)
    prefix_after_indent = m.group(2)  # "templates.TemplateResponse(\n    "template",\n    "
    template_name = m.group(3)
    rest = m.group(4).strip().lstrip(',').strip()
    suffix = m.group(5)  # e.g. ",\n    status_code=422,\n)" or "\n)"

    new_dict = f'{{{rest}}}' if rest else '{}'

    # Reconstruct with request as first arg
    # Find the indent used in prefix_after_indent
    inner_indent = base_indent + '    '
    return (
        f'{base_indent}templates.TemplateResponse(\n'
        f'{inner_indent}request,\n'
        f'{inner_indent}"{template_name}",\n'
        f'{inner_indent}{new_dict},{suffix}'
    )

new_content = pattern.sub(replacer, content)
fixed = content.count('"request": request') - new_content.count('"request": request')
print(f"Fixed: {fixed}")
print(f"Remaining: {new_content.count('\"request\": request')}")

with open('/mnt/c/tools/arrmate/src/arrmate/interfaces/web/routes.py', 'w') as f:
    f.write(new_content)
print("Done.")
