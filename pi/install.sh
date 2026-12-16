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

if [ ! -e /etc/default/typewriterd ]; then
	device=$(ls /dev/serial/by-id/*Arduino* 2>/dev/null | head -n 1 || true)
	cat >/etc/default/typewriterd <<EOF
# Options for typewriterd, see: /opt/typewriter/venv/bin/typewriterd --help
TYPEWRITERD_OPTS="--device ${device:-/dev/ttyACM0}"
EOF
	echo "Created /etc/default/typewriterd (device: ${device:-/dev/ttyACM0})"
fi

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
