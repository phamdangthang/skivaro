import urllib.request
print(urllib.request.urlopen('https://changes.invalid/log').read())
