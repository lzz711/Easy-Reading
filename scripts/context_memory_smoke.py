"""Opt-in paid smoke against the local server; synthetic non-sensitive history."""
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from educator.context import TokenCounter


def main():
    paragraph = ('讨论分工时，我们关注劳动熟练程度、任务切换耗时与工具改进之间的关系。'
                 '讨论结束后，读者会用自己的话复述观点，再提出一个边界条件。'
                 '这些内容是用于测试聊天上下文的虚构学习记录，不是原书引文。')
    messages = []
    for i in range(24):
        question = '请记住：我的测试学习代号是青松-731。' if i == 0 else f'这是第{i+1}次练习，请讨论分工学习安排。'
        messages += [{'role':'user', 'content':question},
                     {'role':'assistant', 'content':f'第{i+1}次练习记录。'+paragraph*5}]
    messages.append({'role':'user', 'content':'我最开始说的测试学习代号是什么？只回答代号。'})
    proof = {'synthetic':True, 'input_rounds':24, 'estimated_input_tokens':TokenCounter().count(messages), 'results':[]}
    for _ in range(2):
        request = Request('http://127.0.0.1:8765/api/chat', data=json.dumps({'messages':messages}).encode(),
                          headers={'Content-Type':'application/json'})
        with urlopen(request, timeout=300) as response:
            result = json.load(response)
        proof['results'].append({k:result.get(k) for k in ('status','answer','context','model_calls','trace','elapsed_seconds')})
        print(json.dumps({k:result.get(k) for k in ('status','answer','context','model_calls','elapsed_seconds')}, ensure_ascii=False), flush=True)
        if result['status'] != 'general':
            break
    target = Path('artifacts/context-memory-smoke.json')
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(proof, ensure_ascii=False, indent=2), encoding='utf-8')
    assert len(proof['results']) == 2
    assert all('青松-731' in r['answer'] for r in proof['results'])
    assert proof['results'][0]['context']['summarized_rounds'] > 0
    assert proof['results'][1]['model_calls'] == 1
    assert not proof['results'][1]['context']['warnings']


if __name__ == '__main__':
    main()
