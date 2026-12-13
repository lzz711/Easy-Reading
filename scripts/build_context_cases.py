"""Freeze a separate, AI-authored context-assembly probe set (no model calls)."""
import hashlib
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from educator.web import Workspace


# Predeclared split by whole reading unit: no original D2L-v1 unit is reused.
# Anchors select verbatim sentences, not generated reference summaries.
SPECS = [
    ('dev', 47, '填充解决什么问题？步幅又适用于什么情况？', ['来，原始图像的边界', '有时，我们可能希望大幅降']),
    ('dev', 47, '为什么卷积核通常选择奇数？保持输入输出高度宽度相同应怎样设置填充？', ['在许多情况下，', '选择奇数的好处是']),
    ('dev', 49, '汇聚层是否需要学习参数？最大汇聚和平均汇聚分别计算什么？', ['汇聚层不包含参数', '这些操作分别称为']),
    ('dev', 49, '汇聚层如何处理多个通道？通道数是否发生变化？', ['在处理多通道输入数据时']),
    ('dev', 56, '批量规范化的拉伸参数与偏移参数是否需要学习？训练和预测时使用的统计量有什么不同？', ['请注意，γ和β是需要', '另外，批量规范化层在']),
    ('dev', 56, '批量规范化对小批量大小有什么要求？为什么不能直接使用大小为1的小批量？', ['如果我们尝试使用大小为1', '所以， 只有使用足够大的小批量']),
    ('dev', 68, 'LSTM的输入门、遗忘门、输出门分别控制什么？', ['我们将其称为输出门', '我们将其称为输入门', '由遗忘门']),
    ('dev', 68, 'LSTM如何长时间保存过去的记忆元？输出门接近0时又会怎样？', ['如果遗忘门始终为1', '而对于输出门接近0']),
    ('holdout', 74, '为什么贪心搜索不能保证最优序列？例子中换成次高概率词元有什么结果？', ['然而，贪心搜索无法保证', '结果，图9.8.2中的输出序列']),
    ('holdout', 74, '束搜索如何在精度与计算成本间折中？束宽是1时等价于什么？', ['束搜索的实际应用则介于', '实际上，贪心搜索可以看作']),
    ('holdout', 80, '多头注意力如何从查询键值产生最后输出？为什么比简单加权平均更有表达力？', ['我们可以用独立学习得到的h组', '最后，将这h个注意', '基于这种设计']),
    ('holdout', 80, '多头注意力实现时通常采用哪种注意力？如何避免计算和参数代价大幅增长？', ['在实现过程中通常选择', '为了避免计算代价和参数代价']),
    ('holdout', 85, '梯度下降的学习率过小和过大各会造成什么问题？', ['如果我们使用的学习率太小', '在这种情况下，x的迭代不能保证']),
    ('holdout', 85, '梯度下降为何能降低目标函数？迭代何时可以停止？', ['我们可以假设在负梯度方向', '例如，当梯度|f']),
    ('holdout', 92, 'Adam使用什么方式估计动量和二次矩？为什么初期需要偏差修正？', ['它使用指数加权移动平均值', '就会获得一个相当大的初始偏差']),
    ('holdout', 92, 'Adam是否总能稳定收敛？本节提到Yogi解决什么问题？', ['有时Adam算法可能由于方差控制不良', '给Adam算法提供了']),
    ('dev', 47, '本节是否列出了作者的个人手机号码？', []),
    ('dev', 68, '本节有没有2026年上海房价的准确预测？', []),
    ('holdout', 74, '这节是否给出了作者的银行账户密码？', []),
    ('holdout', 92, '本节给出明天的双色球中奖号码了吗？', []),
]


def main():
    output = Path('evals/context-assembly-v1')
    if output.exists():
        raise ValueError('数据集已冻结；不允许覆盖。修改标注应另建版本。')
    workspace = Workspace()
    book = workspace.book('4df5e1250ffd47c88a7a430525ef8893')
    source = Path(book['source'])
    text = source.read_text(encoding='utf-8-sig')
    lines = text.splitlines(keepends=True)
    rows = []
    for number, (split, unit, question, anchors) in enumerate(SPECS, 1):
        chapter = workspace.chapter(book, unit)
        lo = sum(map(len, lines[:chapter['start_line'] - 1]))
        hi = sum(map(len, lines[:chapter['end_line']]))
        spans = []
        for anchor in anchors:
            pattern = r'\s*'.join(re.escape(char) for char in anchor if not char.isspace())
            match = re.search(pattern, text[lo:hi])
            if match is None:
                raise ValueError(f'{number}: 未找到逐字锚点 {anchor}')
            a = lo + match.start()
            b = text.find('。', a, hi)
            if b < 0:
                raise ValueError(f'{number}: 证据缺少句末')
            spans.append([a, b + 1])
        rows.append({'id': f'context-{number:02d}', 'split': split, 'chapter_id': unit,
                     'chapter_title': chapter['title'], 'question': question,
                     'answerable': bool(anchors), 'gold_spans': spans,
                     'evidence_text': [text[a:b] for a, b in spans],
                     'annotation_status': 'ai_authored_pending_user_review'})
    output.mkdir(parents=True)
    dataset = '\n'.join(json.dumps(row, ensure_ascii=False) for row in rows) + '\n'
    (output / 'cases.jsonl').write_text(dataset, encoding='utf-8')
    (output / 'manifest.json').write_text(json.dumps({
        'version': 1, 'book_id': book['id'], 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'dataset_sha256': hashlib.sha256((output / 'cases.jsonl').read_bytes()).hexdigest(),
        'split_rule': 'whole-reading-unit dev 47/49/56/68; holdout 74/80/85/92; no d2l-v1 units',
        'algorithm': 'chapter_v1; same top30 ranking; top4; 8000 characters; margin350; no query rewrite',
        'frozen_before_first_comparison': True, 'human_review_count': 0,
        'limitations': 'Small AI-authored mechanism probe. Same book, not independent annotator or generalization benchmark. No answer generation or refusal grading.'
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Frozen {len(rows)} cases in {output}')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
