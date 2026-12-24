#!/bin/sh
# Install typewriterd on a Raspberry Pi (Raspberry Pi OS Bookworm or newer).
# Run as root from this directory:  sudo ./install.sh [--cups]
# Safe to run again after updating the code.
set -eu

cd "$(dirname "$0")"

apt-get update
apt-get install -y python3-venv

id typewriter >/dev/null 2>&1 || useradd --system --groups dialout --no-create-home typewriter

python3 -m venv /opt/typewriter/venv
/opt/typewriter/venv/bin/pip install --upgrade .
ln -sf /opt/typewriter/venv/bin/typewriter-print /usr/local/bin/typewriter-print
ln -sf /opt/typewriter/venv/bin/typewriter-test /usr/local/bin/typewriter-test
ln -sf /opt/typewriter/venv/bin/typewriter-testpage /usr/local/bin/typewriter-testpage
ln -sf /opt/typewriter/venv/bin/typewriter-art /usr/local/bin/typewriter-art
ln -sf /opt/typewriter/venv/bin/typewriter-chat /usr/local/bin/typewriter-chat

if [ ! -e /etc/default/typewriterd ]; then
	cat >/etc/default/typewriterd <<EOF
# Options for typewriterd, see: /opt/typewriter/venv/bin/typewriterd --help
# The serial port of the Mega is detected automatically (--device auto);
# set it explicitly if several USB serial devices are connected, e.g.
# --device /dev/serial/by-id/usb-1a86_USB2.0-Serial-if00-port0
TYPEWRITERD_OPTS=""
EOF
	echo "Created /etc/default/typewriterd"
elif grep -q -- "--device /dev/ttyACM0" /etc/default/typewriterd && [ ! -e /dev/ttyACM0 ]; then
	# fix the port written by older versions of this script
	sed -i 's#--device /dev/ttyACM0#--device auto#' /etc/default/typewriterd
	echo "Updated /etc/default/typewriterd: --device auto"
fi

# what the typewriter knows in conversation mode; never overwrites your edits
install -d -m 755 /etc/typewriter/knowledge/en
for f in knowledge/*.md knowledge/en/*.md; do
	[ -e "/etc/typewriter/$f" ] || install -m 644 "$f" "/etc/typewriter/$f"
done

install -m 644 systemd/typewriterd.service /etc/systemd/system/typewriterd.service
systemctl daemon-reload
systemctl enable typewriterd
systemctl restart typewriterd

if [ "${1:-}" = "--cups" ]; then
	# CUPS queue "Typewriter": converts documents to plain text and
	# hands them to typewriterd.
	apt-get install -y cups cups-filters
	ppd=$(lpinfo -m 2>/dev/null | awk 'tolower($0) ~ /textonly/ {print $1; exit}')
	if [ -n "$ppd" ]; then
		lpadmin -p Typewriter -E -v socket://localhost:9100 -m "$ppd" \
			-D "Panasonic KX-R191" -o printer-is-shared=true
		echo "CUPS queue 'Typewriter' created: lp -d Typewriter file.txt"
	else
		echo "WARNING: no text-only CUPS driver found, CUPS queue not created." >&2
		echo "Printing with typewriter-print or port 9100 works anyway." >&2
	fi
fi

echo "Done. Test with: echo 'Hello world' | typewriter-print"
