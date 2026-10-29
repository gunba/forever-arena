"""Find and render an agent's conversation, so the two sudden-death finalists can read each other's.

A real subagent's conversation is the Pi session file named after its subagent ID, under the session
directory of the conversation that started it (~/.pi/agent/subagents/sessions/<parent>/<time>_<id>.jsonl).
A headless agent's is session.jsonl in its workspace.
"""
import json
import os
from pathlib import Path

SESSIONS = Path(os.environ.get('PI_SUBAGENT_SESSIONS', Path.home() / '.pi/agent/subagents/sessions'))
# Long tool output is cut to this many characters; the agent's own words are kept whole.
TOOL_OUTPUT_CHARS = 2500


def agent_id(root, workspace):
    """The subagent ID the caller recorded for a workspace in subagents.json, or None."""
    try:
        entries = json.loads((root / 'subagents.json').read_text())
    except (OSError, ValueError):
        return None
    for entry in entries:
        if entry.get('workspace') == workspace and entry.get('status') == 'fulfilled':
            value = entry.get('value')
            if isinstance(value, str) and value.startswith('{'):
                value = json.loads(value)
            return (value.get('id') or value.get('agentId')) if isinstance(value, dict) else value
    return None


def find(root, workspace):
    """The session file of a workspace's agent, or None."""
    local = root / 'agents' / workspace / 'session.jsonl'
    if local.is_file():
        return local
    identity = agent_id(root, workspace)
    if not identity:
        return None
    matches = sorted(SESSIONS.glob(f'*/*_{identity}.jsonl'), key=lambda path: path.stat().st_mtime)
    return matches[-1] if matches else None


def _text(content):
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if block.get('type') == 'text':
            parts.append(block.get('text', ''))
    return '\n'.join(parts)


def _call(block):
    arguments = block.get('arguments') or {}
    if block.get('name') == 'bash' and 'command' in arguments:
        return f"$ {arguments['command']}"
    shown = {key: value for key, value in arguments.items() if key != 'description'}
    text = json.dumps(shown, ensure_ascii=False)
    return f"{block.get('name')}: {text[:1500]}{'…' if len(text) > 1500 else ''}"


def render(path):
    """Return the conversation as Markdown: messages, reasoning summaries, commands and (shortened) results."""
    lines, entries = [], 0
    for raw in Path(path).read_text(errors='replace').splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if row.get('type') != 'message':
            continue
        message = row.get('message') or {}
        role = message.get('role')
        if role == 'user':
            entries += 1
            lines += [f'## Message to the agent ({row.get("timestamp", "")[:19]})', '', _text(message.get('content')), '']
        elif role == 'assistant':
            for block in message.get('content') or []:
                kind = block.get('type')
                if kind == 'text' and block.get('text', '').strip():
                    entries += 1
                    lines += ['### Agent', '', block['text'], '']
                elif kind == 'thinking' and block.get('thinking', '').strip():
                    entries += 1
                    lines += ['### Agent (reasoning)', '', block['thinking'], '']
                elif kind == 'toolCall':
                    entries += 1
                    lines += ['```', _call(block), '```']
        elif role == 'toolResult':
            text = _text(message.get('content'))
            if len(text) > TOOL_OUTPUT_CHARS:
                text = text[:TOOL_OUTPUT_CHARS] + f'\n… ({len(text) - TOOL_OUTPUT_CHARS:,} more characters)'
            lines += ['```', text, '```', '']
    return '\n'.join(lines), entries
