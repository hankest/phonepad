#!/bin/sh
# Installs Phonepad for the current user. "./install.sh remove" takes it out again.
set -e
cd "$(dirname "$0")"
bin=$HOME/.local/bin/phonepad
entry=${XDG_DATA_HOME:-$HOME/.local/share}/applications/io.github.hankest.phonepad.desktop
if [ "$1" = remove ]; then
    rm -f "$bin" "$entry"
    echo "Phonepad is removed."
    exit
fi
command -v uxplay >/dev/null || echo "Note: UxPlay is missing, so there will be no picture. See the README."
python3 phonepad.py --test >/dev/null || { echo "Something is missing. Install the packages listed in the README first."; exit 1; }
install -Dm755 phonepad.py "$bin"
mkdir -p "$(dirname "$entry")"
sed "s|^Exec=.*|Exec=\"$bin\"|" phonepad.desktop > "$entry"
echo "Done. Open Phonepad from your app menu."
