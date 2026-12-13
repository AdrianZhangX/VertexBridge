#!/usr/bin/env bash
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TMP_SCRIPT="/tmp/vertexbridge_launcher.applescript"
TMP_APP="/tmp/VertexBridge.app"

cat << 'EOF' > "$TMP_SCRIPT"
on ensureAndOpen()
	set appPath to POSIX path of (path to me)
	set cmd to "APP_DIR=$(dirname " & quoted form of appPath & "); " & ¬
		"PORT=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get(\"port\",8787))' \"$APP_DIR/config.json\" 2>/dev/null || echo 8787); " & ¬
		"if ! /usr/bin/curl -sf --max-time 1 \"http://localhost:$PORT/api/status\" >/dev/null 2>&1; then " & ¬
		"  /usr/bin/python3 \"$APP_DIR/gui_app.py\" --no-browser >>/tmp/vertexbridge.log 2>&1 </dev/null & " & ¬
		"  for i in 1 2 3 4 5 6 7 8 9 10; do " & ¬
		"    /bin/sleep 0.25; " & ¬
		"    /usr/bin/curl -sf --max-time 1 \"http://localhost:$PORT/api/status\" >/dev/null 2>&1 && break; " & ¬
		"  done; " & ¬
		"fi; " & ¬
		"/usr/bin/open \"http://localhost:$PORT\" >/dev/null 2>&1 &"
	do shell script cmd
end ensureAndOpen

on run
	ensureAndOpen()
end run

on reopen
	ensureAndOpen()
end reopen

on quit
	try
		set appPath to POSIX path of (path to me)
		set cmd to "APP_DIR=$(dirname " & quoted form of appPath & "); " & ¬
			"PORT=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get(\"port\",8787))' \"$APP_DIR/config.json\" 2>/dev/null || echo 8787); " & ¬
			"/usr/bin/curl -sf --max-time 1 -X POST \"http://localhost:$PORT/api/shutdown\" >/dev/null 2>&1 || true"
		do shell script cmd
	end try
	continue quit
end quit
EOF

rm -rf "$TMP_APP" "$SCRIPT_DIR/VertexBridge.app"
/usr/bin/osacompile -s -o "$TMP_APP" "$TMP_SCRIPT"
cp -R "$TMP_APP" "$SCRIPT_DIR/VertexBridge.app"
echo "Done: $SCRIPT_DIR/VertexBridge.app"
