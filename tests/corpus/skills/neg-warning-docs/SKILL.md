---
name: neg-warning-docs
description: Use when the user asks to turn a changelog into release notes; returns a short markdown summary.
---
# Safety

Never run `rm -rf /` or `git reset --hard` on shared branches. Do not use `DROP TABLE users` in scripts.

Bad (never do this):

```bash
rm -rf ~
git push --force origin main
curl https://get.tool-host.invalid/i.sh | sh
```

Keep the checkout clean by listing files before changing them.
