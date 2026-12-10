#!/bin/sh
# Update b3py from GitHub.
#   ./update.sh          download and install the latest version
#   ./update.sh --check  only check whether an update is available
# Your settings in conf/, the database in data/ and your own plugins in extplugins/ are not touched.
cd "$(dirname "$0")" || exit 1

if [ ! -d .git ]; then
    echo "This folder is not a git clone. Install b3py with:"
    echo "  git clone https://github.com/Chris-The-Tuner/b3py.git"
    exit 1
fi

git fetch --quiet origin || { echo "Could not reach GitHub."; exit 1; }
branch=$(git rev-parse --abbrev-ref HEAD)
behind=$(git rev-list --count "HEAD..origin/$branch")

if [ "$behind" = "0" ]; then
    echo "b3py $(python3 -c 'import b3; print(b3.__version__)') is up to date."
    exit 0
fi

echo "$behind new change(s) available:"
git log --oneline "HEAD..origin/$branch"
[ "$1" = "--check" ] && exit 0

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo
    echo "You changed files that belong to b3py:"
    git status --short --untracked-files=no
    echo "Put your settings into conf/ (not conf/examples/), then undo the change with:"
    echo "  git checkout -- <file>"
    exit 1
fi

old=$(git rev-parse HEAD)
git merge --ff-only --quiet "origin/$branch" || exit 1

if ! git diff --quiet "$old" HEAD -- conf/examples; then
    echo
    echo "New or changed default settings (conf/examples/):"
    git diff --stat "$old" HEAD -- conf/examples
fi
echo
echo "Updated to b3py $(python3 -c 'import b3; print(b3.__version__)'). Restart the bot to use it."
