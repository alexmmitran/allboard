#!/bin/bash
# Pornește Allboard cu căutarea la ANAF după CUI. Închide fereastra ca să-l oprești.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Lipsește Python 3. Instalează-l de pe python.org, apoi încearcă din nou."
  read -r -n 1 -p "Apasă o tastă ca să închizi."
  exit 1
fi
python3 allboard_server.py
