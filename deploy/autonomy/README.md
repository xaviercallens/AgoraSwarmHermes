# Units for the hourly loop and the listener

Templates for systemd user units. Replace `@ASH@` with the checkout the units run from (never the one you edit), `@PY@` with a Python that has PyYAML,
`@STATE@` and `@CACHE@` with the state and cache directories. Run with an allowlisted environment (`env -i`): the loop refuses to start if a provider key is present.

```ini
# ash-hourly-improve.service
[Service]
Type=oneshot
ExecStart=/usr/bin/env -i HOME=%h USER=%u LANG=C.UTF-8 TZ=UTC PATH=/usr/local/bin:/usr/bin:/bin:%h/.cargo/bin PYTHONPATH=@ASH@/src XDG_RUNTIME_DIR=%t \
  /usr/bin/nice -n 8 @PY@ -m agora_control.cli autonomy hourly-run --state-dir @STATE@ --cache-dir @CACHE@
TimeoutStartSec=3000
MemoryMax=12G
TasksMax=512

# ash-hourly-improve.timer
[Timer]
OnCalendar=*-*-* *:20:00
Persistent=false
[Install]
WantedBy=timers.target

# ash-listener.service: the same command with `autonomy listen`, TimeoutStartSec=1800
# ash-listener.timer:   OnCalendar=*:0/10
```
