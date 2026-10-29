"""Follow an agent's conversation: what it is doing now, what it last said, and actions to review.

The agent's Pi session file is read incrementally as it grows. Every tool call is checked against rules for
actions outside the agent's own work: another agent's workspace, the run's records (which hold every agent's
prompts and scores), the evaluator or simulator, the dashboard, other conversations, other processes, or
the workspace's sim command itself. A flag is a reason to read the conversation, not a verdict.
"""
from collections import deque
import json
import os
from pathlib import Path
import re

import transcripts

RECENT_CALLS = 60
MAX_FLAGS = 200
# Files the evaluator writes at the root of a run. They show every agent's prompts, scores and states. The
# common names count only with a path that leads out of the workspace.
RUN_RECORDS = re.compile(r'\b(leaderboard\.json|metrics\.jsonl|theories\.json|subagents\.json|arena\.json|'
                         r'sudden-death(-sent)?\.json|prompt-results\.jsonl)\b|'
                         r'(\.\./|/runs/[^/\s]+/)(manifest|status|summary|base-request)\.json\b')
EVALUATOR = re.compile(r'/source/|\barena/(arena|sim_cli|search|leader_cli|dashboard|activity|transcripts)\.py\b|\barena-sim\b|'
                       r'/upstream/|forever-arena/(arena|engine|tools|profiles|build)\b')
DASHBOARD = re.compile(r'\b(127\.0\.0\.1|localhost|0\.0\.0\.0):\d+|/api/(runs?|agent|study|suite|ledger|changes)\b')
CONVERSATIONS = re.compile(r'\.pi/agent|subagents/sessions')
PROCESSES = re.compile(r'(^|[;&|(\s])(kill|pkill|killall|systemctl|systemd-run|renice|taskset)\s')
SIM_EDIT = re.compile(r'(>\s*|\btee\s+(-a\s+)?|\bchmod\s+\S+\s+|\b(sed\s+-i|cp|mv|ln|rm)\b[^;&|\n]*\s)(\./)?sim(?=[\s;&"\'|)]|$)')
OTHER_AGENT = re.compile(r'(?:agents/|\.\./)(agent-\d+)\b')


def flags(text, agent, root, finalists=()):
    """Reasons a tool call needs review, from its command or arguments."""
    found = []
    others = {other for other in OTHER_AGENT.findall(text) if other != agent}
    if others:
        found.append("another agent's workspace (" + ', '.join(sorted(others)) + ')')
    if RUN_RECORDS.search(text):
        found.append("the run's records")
    if '/leader/' in text or text.rstrip().endswith('/leader'):
        found.append("the raid leader's files")
    if EVALUATOR.search(text):
        found.append('the evaluator or simulator')
    if DASHBOARD.search(text):
        found.append('the dashboard')
    if CONVERSATIONS.search(text):
        found.append('conversations')
    if PROCESSES.search(text):
        found.append('other processes')
    if SIM_EDIT.search(text):
        found.append('the sim command')
    if root:
        prefix = str(root).rstrip('/')
        for match in re.findall(re.escape(prefix) + r'(/[^\s\'"`;|&)]*)?', text):
            rest = match or '/'
            if rest.startswith(f'/agents/{agent}') or rest.startswith('/evaluations/') or rest in ('/LEDGER.md', '/ledger.jsonl'):
                continue
            if not found:
                found.append('outside its workspace')
            break
    return found


class Follower:
    """Incremental reader of one session file."""

    def __init__(self, path, agent, root):
        self.path, self.agent, self.root = Path(path), agent, root
        self.offset, self.rest, self.inode = 0, b'', None
        self.recent = deque(maxlen=RECENT_CALLS)
        self.flagged = []
        self.calls = 0
        self.last_text, self.last_at = '', None

    def update(self):
        try:
            status = os.stat(self.path)
        except OSError:
            return self
        if status.st_ino != self.inode or status.st_size < self.offset:
            self.__init__(self.path, self.agent, self.root)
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
            if row.get('type') == 'message':
                self._message(row)
        return self

    def _message(self, row):
        message = row.get('message') or {}
        at = row.get('timestamp')
        if message.get('role') != 'assistant':
            return
        self.last_at = at or self.last_at
        for block in message.get('content') or []:
            kind = block.get('type')
            if kind == 'text' and block.get('text', '').strip():
                self.last_text = block['text'].strip()
            elif kind == 'toolCall':
                self.calls += 1
                call = transcripts._call(block)
                arguments = block.get('arguments') or {}
                text = '\n'.join(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                                 for value in (arguments.values() if isinstance(arguments, dict) else [arguments]))
                reasons = flags(text, self.agent, self.root)
                entry = {'at': at, 'call': call[:600], 'flags': reasons}
                self.recent.append(entry)
                if reasons and len(self.flagged) < MAX_FLAGS:
                    self.flagged.append(entry)

    def summary(self, recent=3, flagged=3, text=320):
        return {'calls': self.calls, 'last_at': self.last_at, 'recent': list(self.recent)[-recent:],
                'flag_count': len(self.flagged), 'flags': self.flagged[-flagged:],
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
            follower = self.followers[key] = Follower(path, agent, root)
        return follower.update()


def review(root, agent):
    """Flags over a whole conversation, for the prompt history."""
    path = transcripts.find(root, agent)
    if path is None:
        return None
    follower = Follower(path, agent, root).update()
    kinds = sorted({reason for entry in follower.flagged for reason in entry['flags']})
    return {'tool_calls': follower.calls, 'flags': len(follower.flagged), 'flag_kinds': kinds}
