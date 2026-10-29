"""Follow an agent's conversation for the dashboard: its latest commands and what it last said.

The agent's Pi session file is read incrementally as it grows, so a dashboard refresh costs only the new lines.
"""
from collections import deque
import json
import os
from pathlib import Path

import transcripts

RECENT_CALLS = 60


class Follower:
    """Incremental reader of one session file."""

    def __init__(self, path):
        self.path = Path(path)
        self.offset, self.rest, self.inode = 0, b'', None
        self.recent = deque(maxlen=RECENT_CALLS)
        self.calls = 0
        self.last_text, self.last_at = '', None

    def update(self):
        try:
            status = os.stat(self.path)
        except OSError:
            return self
        if status.st_ino != self.inode or status.st_size < self.offset:
            self.__init__(self.path)
            self.inode = status.st_ino
        if status.st_size == self.offset:
            return self
        with self.path.open('rb') as stream:
            stream.seek(self.offset)
            data = stream.read()
        self.offset += len(data)
        lines = (self.rest + data).split(b'\n')
        self.rest = lines.pop()
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            message = row.get('message') or {}
            if row.get('type') != 'message' or message.get('role') != 'assistant':
                continue
            self.last_at = row.get('timestamp') or self.last_at
            for block in message.get('content') or []:
                if block.get('type') == 'text' and block.get('text', '').strip():
                    self.last_text = block['text'].strip()
                elif block.get('type') == 'toolCall':
                    self.calls += 1
                    self.recent.append({'at': row.get('timestamp'), 'call': transcripts._call(block)[:600]})
        return self

    def summary(self, recent=3, text=320):
        return {'calls': self.calls, 'last_at': self.last_at, 'recent': list(self.recent)[-recent:],
                'last_text': self.last_text[-text:] if text else self.last_text}


class Registry:
    """Followers for every agent of the runs a process watches, found again when a session appears."""

    def __init__(self):
        self.followers, self.missing = {}, {}

    def get(self, root, agent, now):
        key = (str(root), agent)
        follower = self.followers.get(key)
        if follower is None:
            if now - self.missing.get(key, -1e9) < 20:
                return None
            path = transcripts.find(root, agent)
            if path is None:
                self.missing[key] = now
                return None
            follower = self.followers[key] = Follower(path)
        return follower.update()
