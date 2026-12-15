#!/bin/bash
# Usage: ./install_autorun.sh [jetson|opencv|dummy] [/dev/ttyUSB0]
# Run as your normal user (not root) from the folder holding these files.
set -e
BACKEND="${1:-jetson}"
PORT="${2:-/dev/ttyUSB0}"
U="$(whoami)"
mkdir -p "$HOME/sundock/queue" "$HOME/sundock/done" "$HOME/sundock/models"
cp sundock_classify.py "$HOME/sundock/"
# serial access without sudo
sudo usermod -aG dialout "$U"
# let the script power off without a password prompt
echo "$U ALL=(root) NOPASSWD: /sbin/shutdown, /usr/sbin/shutdown" | sudo tee /etc/sudoers.d/sundock-shutdown >/dev/null
sudo chmod 440 /etc/sudoers.d/sundock-shutdown
sed -e "s#__USER__#$U#g" -e "s#__BACKEND__#$BACKEND#g" -e "s#__PORT__#$PORT#g" \
    sundock-run.service | sudo tee /etc/systemd/system/sundock-run.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable sundock-run.service
# start in dev mode so the board doesn't switch itself off while you're setting up
touch "$HOME/sundock/NO_SHUTDOWN"
echo "Installed. Dev mode is ON (~/sundock/NO_SHUTDOWN). Delete that file for the real demo."
echo "Log: ~/sundock/run.log   Results: ~/sundock/results.csv"
echo "Log out and back in (or reboot) once so the dialout group applies."
