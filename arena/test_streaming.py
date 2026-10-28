import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from search import read_agent


class AgentStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_large_tool_event_does_not_hide_final_message(self):
        script = (
            'import json\n'
            'print(json.dumps({"type":"tool_execution_end","result":"x"*70000}))\n'
            'print(json.dumps({"type":"message_end","message":{"role":"assistant",'
            '"content":[{"type":"text","text":"done"}],'
            '"usage":{"input":4,"output":2,"cacheRead":7,"cost":{"total":0.125}}}}))\n'
        )
        expected_tool = {'type': 'tool_execution_end', 'result': 'x' * 70000}
        expected_message = {'role': 'assistant', 'content': [{'type': 'text', 'text': 'done'}],
                            'usage': {'input': 4, 'output': 2, 'cacheRead': 7, 'cost': {'total': 0.125}}}
        expected = (json.dumps(expected_tool) + '\n' +
                    json.dumps({'type': 'message_end', 'message': expected_message}) + '\n').encode()
        process = await asyncio.create_subprocess_exec(sys.executable, '-c', script, stdout=asyncio.subprocess.PIPE)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'events.jsonl'
            message, usage = await asyncio.wait_for(read_agent(process, path), 10)
            self.assertEqual(await process.wait(), 0)
            self.assertEqual(path.read_bytes(), expected)
        self.assertEqual(message, expected_message)
        self.assertEqual(usage, {'input': 4, 'output': 2, 'cache_read': 7, 'cost': 0.125})


if __name__ == '__main__':
    unittest.main()
