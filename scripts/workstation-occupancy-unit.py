#!/usr/bin/env python3
"""Render one optional local socket and a pinned, one-request service. Never install or start."""
import argparse
import re


def render(kind, sha, uid, group, probe='process'):
    if (not re.fullmatch('[0-9a-f]{40}', sha) or not 0 < uid < 2**32 - 1
            or not re.fullmatch('[a-z_][a-z0-9_-]{0,31}', group) or probe not in ('process','directory')):
        raise ValueError('Invalid revision, UID or group')
    name = 'xdocker-occupancy' if probe=='process' else 'xdocker-directory-check'
    subject = 'process occupancy' if probe=='process' else 'restricted directory metadata'
    if kind == 'socket':
        return f'''[Unit]
Description=XDocker local {subject} checks

[Socket]
ListenStream=/run/{name}.sock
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
Description=XDocker one-shot {subject} check
CollectMode=inactive-or-failed

[Service]
Type=exec
User=root
Group=root
ExecStart=/usr/bin/python3 -ISB /usr/local/lib/{name}/{sha}/{probe}_probe.py {uid}
StandardInput=socket
StandardOutput=null
StandardError=null
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet={'CAP_SYS_PTRACE CAP_DAC_READ_SEARCH' if probe=='process' else 'CAP_DAC_READ_SEARCH'}
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
InaccessiblePaths={'-/data' if probe=='process' else '-/data/backups -/data/apps -/data/databases -/data/volumes -/data/docker'}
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
    parser.add_argument('--probe', choices=('process','directory'), default='process')
    options = parser.parse_args()
    print(render(options.unit, options.sha, options.uid, options.group, options.probe), end='')
