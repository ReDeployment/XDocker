#!/usr/bin/env python3
"""Render one optional local socket and a pinned, one-request service. Never install or start."""
import argparse
import re


def render(kind, sha, uid, group):
    if (not re.fullmatch('[0-9a-f]{40}', sha) or not 0 < uid < 2**32 - 1
            or not re.fullmatch('[a-z_][a-z0-9_-]{0,31}', group)):
        raise ValueError('Invalid revision, UID or group')
    if kind == 'socket':
        return f'''[Unit]
Description=XDocker local process occupancy checks

[Socket]
ListenStream=/run/xdocker-occupancy.sock
SocketUser=root
SocketGroup={group}
SocketMode=0660
Accept=yes
MaxConnections=4
Backlog=4
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
'''
    if kind != 'service':
        raise ValueError('Unknown unit')
    return f'''[Unit]
Description=XDocker one-shot process occupancy check
CollectMode=inactive-or-failed

[Service]
Type=exec
User=root
Group=root
ExecStart=/usr/bin/python3 -ISB /usr/local/lib/xdocker-occupancy/{sha}/process_probe.py {uid}
StandardInput=socket
StandardOutput=null
StandardError=null
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=CAP_SYS_PTRACE CAP_DAC_READ_SEARCH
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
InaccessiblePaths=-/data
PrivateTmp=yes
PrivateDevices=yes
PrivateNetwork=yes
RestrictAddressFamilies=AF_UNIX
RestrictNamespaces=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallFilter=~@debug @mount @privileged @raw-io @reboot @swap
RuntimeMaxSec=8
TimeoutStopSec=1
MemoryMax=64M
TasksMax=1
Nice=10
'''


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('unit', choices=('socket', 'service'))
    parser.add_argument('--sha', required=True)
    parser.add_argument('--uid', required=True, type=int)
    parser.add_argument('--group', required=True)
    options = parser.parse_args()
    print(render(options.unit, options.sha, options.uid, options.group), end='')
