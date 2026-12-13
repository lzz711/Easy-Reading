"""Build a PDF-grounded AI-reviewed dataset; never claims human approval."""
import argparse
import hashlib
import json
import logging
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from educator.eval_lab import sha,save,validation_report
from pipeline_utils import atomic_text

SECTIONS=[
    (1,'4.4 模型选择、欠拟合和过拟合',157,166,'dev',None),
    (2,'4.6 暂退法（Dropout）',174,180,'dev','4.7 前向传播、反向传播和计算图'),
    (3,'4.5 权重衰减',167,173,'test',None),
    (4,'4.9 环境和分布偏移',188,198,'test','4.10 实战Kaggle比赛：预测房价'),
    (5,'5.2 参数管理',215,222,'test','5.3 延后初始化'),
    (6,'5.5 读写文件',226,229,'test','5.6 GPU'),
]
BOOK='动手学深度学习-PyTorch（第二版）'


def extract(pdf):
    from pypdf import PdfReader
    logging.getLogger('pypdf').setLevel(logging.ERROR)
    reader=PdfReader(pdf);sections=[]
    for sid,title,lo,hi,split,stop in SECTIONS:
        pages=[];begun=False
        for number in range(lo,hi+1):
            text=reader.pages[number-1].extract_text() or ''
            if not begun:
                if title not in text:continue
                text=text.split(title,1)[1].lstrip();begun=True
            ended=bool(stop and stop in text)
            if ended:text=text.split(stop,1)[0]
            lines=[line.rstrip() for line in text.splitlines() if not re.match(r'^\d+\s+[45]\.\s|^[45]\.\d+\.\s+.*\s\d+$',line)]
            text='\n'.join(lines).replace('\x00','').strip()
            if text:pages.append({'pdf_page':number,'printed_page':reader.page_labels[number-1],'text':text})
            if ended:break
        if not begun:raise ValueError(f'Section not found: {title}')
        sections.append({'id':sid,'title':title,'split':split,'pages':pages})
    return sections,len(reader.pages)


def build(pdf):
    package=ROOT/'evals/d2l-v1'
    if package.exists():raise ValueError('Dataset already exists; create a new version instead of overwriting labels.')
    sections,page_count=extract(pdf)
    source=ROOT/'examples/d2l-eval/d2l-selected.md'
    parts=[f'# {BOOK}\n\n本地PDF指定六小节摘取；AI复核，等待用户验收。公式布局和代码缩进不保证完整。\n']
    chapters=[];page_map={};ranges={}
    for section in sections:
        start=''.join(parts).count('\n')+1
        parts.append(f"\n## {section['title']}\n")
        for page in section['pages']:
            parts.append(f"\n### PDF页{page['pdf_page']} / 书页{page['printed_page']}\n\n")
            offset=len(''.join(parts))
            parts.append(page['text']+'\n')
            page_map[(section['id'],page['pdf_page'])]=(offset,page['text'])
        end=''.join(parts).count('\n')
        ranges[section['id']]=[start,end]
        chapters.append({'id':section['id'],'title':section['title'],'start_line':start,'end_line':end})
    text=''.join(parts)
    if source.exists() and source.read_text(encoding='utf-8')!=text:raise ValueError('Source snapshot already exists with different content.')
    atomic_text(source,text)
    cases=[];section_by_id={s['id']:s for s in sections}

    def add(cid,sid,category,q,answer,points,evidence=(),history=None):
        section=section_by_id[sid];spans=[];quotes=[];pages=[]
        for page,start,end in evidence:
            offset,body=page_map[(sid,page)]
            a=body.index(start);b=body.index(end,a)+len(end)
            quotes.append(body[a:b]);spans.append([offset+a,offset+b]);pages.append(page)
        cases.append({'id':cid,'split':section['split'],'book_title':BOOK,'chapter_id':sid,'chapter_title':section['title'],
            'category':category,'language':'zh','concept_group':cid.lower(),'question':q,'history':history or [],'pilot':False,
            'answerable':bool(evidence),'reference_answer':answer,'required_points':points,'evidence_text':quotes,'evidence_spans':spans,
            'source_pdf_pages':pages or [p['pdf_page'] for p in section['pages']], 'chapter_lines':ranges[sid],
            'annotation_status':'ai_reviewed','review_method':'ai','reviewer':'AI:Codex/source-reading',
            'review_checks':{'answer':True,'evidence':True,'scope':True},
            'review_notes':'AI逐题核对指定小节；非独立人工金标。无答案标签指该小节未给出所求具体数据/保证。',
            'origin':'ai_authored_pdf_grounded','user_acceptance':'pending'})

    add('D01',1,'definition','训练误差与泛化误差有什么区别，为什么不能精确计算后者？','前者在训练集上计算；后者是同一原始分布无限样本上的期望误差，实际无法获得无限样本，只能用独立测试集估计。',['训练集误差','总体期望误差','独立测试集估计'],[(158,'训练误差（trainingerror','的数据样本构成。')])
    add('D02',1,'book_detail','本节特别说明：除非另有说明，书中实验报告的准确度严格说是测试集准确度还是验证集准确度？','是验证集准确度；书中通常实际使用训练集和验证集，没有真正的独立测试集。',['验证集准确度','没有真正测试集'],[(160,'除非另有明确说明','确度。')])
    add('D03',1,'calculation','采用5折交叉验证，每轮用几份训练、几份验证，一共训练几轮，怎样汇总？','每轮4份训练、1份验证，共5轮，对各轮结果取平均。',['4份训练1份验证','5轮','结果平均'],[(161,'当训练数据稀缺时','来估计训练和验证误差。')])
    add('D04',1,'diagnosis','训练误差和验证误差都很大且差距很小，本节倾向如何诊断？','更符合欠拟合；模型无法降低训练误差，可能需要更复杂的模型。',['欠拟合','无法充分降低训练误差'],[(161,'当我们比较训练和验证误差时','欠拟合（underfitting）')])
    add('D05',1,'followup','那训练误差明显更低、验证误差仍较大时，应该警惕什么？','应警惕过拟合，即训练拟合好但对验证数据泛化差。',['过拟合','训练与验证差距'],[(161,'另一方面，当我们的训练误差明显低于验证误差','过拟合（overfitting）')],history=[{'role':'user','content':'我正在比较模型的训练误差与验证误差。'},{'role':'assistant','content':'请继续说明你观察到的误差情况。'}])
    add('D06',1,'boundary','参数很少的简单模型，在只有一两个训练样本时就一定不会过拟合吗？','不能保证。即使简单模型也很容易过拟合一两个样本，样本量也是关键因素。',['不能保证','简单模型也可能过拟合极少样本'],[(160,'3. 训练样本的数量。','个样本的数据集则需要一个极其灵活的模型。')])
    add('D07',1,'causal','为什么记住患者基因和痴呆标签的对应关系，不等于找到可泛化规律？','部署时需要判断从未见过的患者；记住身份和标签不能保证对新个体有效预测。',['新患者','记忆身份不等于泛化'],[(157,'我们不想让模型只会做这样的事情','才会作出有效的预测。')])
    add('D08',1,'fact','本节列出哪些倾向于影响泛化的因素？','可调整参数的数量、参数取值、训练样本数量。',['参数数量','参数取值','样本数量'],[(160,'1. 可调整参数的数量。','个样本的数据集则需要一个极其灵活的模型。')])
    add('D09',1,'unanswerable','请给出本节多项式回归实验报告的三次重复实验p值与置信区间。','本节没有报告所求三次重复实验p值和置信区间，不能补造。',['说明小节没有该统计报告','不编造数值'])
    add('D10',1,'unanswerable','本节保证任何任务泛化差距低于1%所需的最少样本数是多少？','没有适用于任意任务的这种保证或最少样本数。',['没有统一保证','不编造样本阈值'])
    add('D11',2,'code','dropout_layer中暂退概率分别为0和1时，输出如何处理？','0时返回原输入，1时返回同形状全零张量，避免除以零。',['0返回X','1返回zeros_like'],[(176,'def dropout_layer','return mask * X / (1.0 - dropout)')])
    add('D12',2,'calculation','按本节无偏暂退法，h=2、丢弃概率p=0.25，节点保留时输出多少，期望多少？','保留时2/(1-0.25)=8/3，约2.667；期望仍为2。',['保留值8/3','期望2'],[(175,'在标准暂退法正则化中','即E[h′] = h。')])
    add('D13',2,'boundary','本节说测试时绝对不能使用暂退法吗？请说明通常做法与例外。','通常测试不使用；也有测试时多次使用不同暂退遮盖来估计预测不确定性的例外。',['通常不使用','多次遮盖估计不确定性'],[(176,'通常，我们在测试时不用暂退法。','发挥更稳定。')])
    add('D14',2,'book_detail','本节两隐藏层示例把dropout放在什么位置，两层暂退概率各是多少？','应用于隐藏层激活函数之后的输出，第一层0.2、第二层0.5，只在训练期间有效。',['激活后','0.2和0.5','训练期间'],[(177,'我们可以将暂退法应用于每个隐藏层的输出','设置为0.2和0.5，并且暂退法只在训练期间有效。')])
    add('D15',2,'calculation','10类标签随机均匀分配，若网络训练集全记住而测试准确度约10%，泛化差距约多少？','训练准确度约100%，测试约10%，相差约90个百分点。',['约90个百分点','100%减10%'],[(174,'即使我们有比特征多得多的样本','如此严重的过拟合。')])
    add('D16',2,'followup','所以p=0.8表示保留80%的节点，对吗？','不对，本节p是丢弃概率，p=0.8意味着约80%丢弃、20%保留。',['p为丢弃概率','约20%保留'],[(176,'要实现单层的暂退法函数','把剩下的丢弃。')],history=[{'role':'user','content':'我们讨论的是本节dropout_layer中的dropout参数。'},{'role':'assistant','content':'你可以说说对这个参数的理解。'}])
    add('D17',2,'causal','为什么保留下来的激活要除以1-p，而不是仅把部分节点置零？','为了消除期望偏差，使暂退后的激活期望等于原激活。',['保持期望不变','按保留比例缩放'],[(175,'在标准暂退法正则化中','即E[h′] = h。')])
    add('D18',2,'book_detail','本节从零实现的两隐藏层网络，输入、两个隐藏层和输出维度分别是多少？','784、256、256、10。',['输入784','隐藏256与256','输出10'],[(177,'我们定义具有两个隐藏层的多层感知机','num_inputs, num_outputs, num_hiddens1, num_hiddens2 = 784, 10, 256, 256')])
    add('D19',2,'unanswerable','请给出本节保证适用于所有数据集的唯一最优暂退概率。','没有这样的统一最优值，本节示例配置不能当普适保证。',['无统一最优值','不把示例当保证'])
    add('D20',2,'unanswerable','本节暂退法实验使用的GPU精确型号、三次重复的准确率标准差各是多少？','该小节没有给出所求GPU型号和三次重复的准确率标准差。',['说明资料不足','不编造硬件与标准差'])
    add('T01',3,'definition','权重衰减如何改变优化目标，正则化常数如何选择？','把权重范数惩罚加到预测损失上，用非负超参数lambda权衡，并通过验证数据选择。',['预测损失加惩罚','非负lambda','验证数据'],[(168,'要保证','我们使用验证数据拟合：')])
    add('T02',3,'boundary','lambda=0与增大lambda，对本节模型的约束分别意味着什么？','0恢复原损失；较大正lambda对权重大小约束更强。',['0恢复原损失','lambda大约束强'],[(168,'对于λ = 0','限制∥w∥的大小。'),(168,'较小的 λ值','λ值对w的约束更大。')])
    add('T03',3,'contrast','本节如何比较L2与L1惩罚对特征权重的影响？','L2重罚大权重，倾向在多特征间分配权重；L1倾向只保留少部分特征，令其余权重为零。',['L2分散权重','L1稀疏/特征选择'],[(168,'使用L2范数的一个原因','这可能是其他场景下需要的。')])
    add('T04',3,'misconception','本节的PyTorch简洁实现是否对偏置也设置了权重衰减？','没有，示例只给weight设置weight_decay，bias单独成组而不衰减；也不能据此说所有实践都不惩罚偏置。',['示例bias不衰减','weight单独设置','非普遍定律'],[(171,'在下面的代码中','所以偏置参数b不会衰减。'),(168,'是否对相应的偏置','偏置项不会被正则化。')])
    add('T05',3,'book_detail','为突出过拟合，高维线性回归示例的训练数、测试数、输入维度和批量大小分别是多少？','20、100、200、5。',['训练20测试100','维度200','batch5'],[(169,'为了使过拟合的效','n_train, n_test, num_inputs, batch_size = 20, 100, 200, 5')])
    add('T06',3,'book_detail','本节从零实现里lambda=0与lambda=3的权重L2范数约是多少？它们是哪一类数值？','示例分别约12.96和0.356，是该次运行输出，不是任何运行固定保证。',['约12.96','约0.356','示例输出'],[(170,'train(lambd=0)','12.963241577148438'),(171,'train(lambd=3)','0.3556520938873291')])
    add('T07',3,'calculation','按本节l2_penalty实现，w=[3,4]时返回多少？','(3^2+4^2)/2=12.5。',['平方和除以2','12.5'],[(170,'def l2_penalty','return torch.sum(w.pow(2)) / 2')])
    add('T08',3,'followup','所以训练误差增大，就足以说明这次正则化失败了吗？','不足以；本节权重衰减例子训练误差增大而测试误差减小，正是期望的效果，应结合验证/泛化表现看。',['不足以','示例训练增大测试减小'],[(171,'下面，我们使用权重衰减','则化中得到的效果。')],history=[{'role':'user','content':'我给本节线性回归增加了权重衰减。'},{'role':'assistant','content':'请继续说说你观察到的训练现象。'}])
    add('T09',3,'unanswerable','请给出本节保证适用于我尚未提供的数据集的最优weight_decay数值。','本节没有对未知数据集给出这种最优数值保证。',['无数据不能保证','不编造最优值'])
    add('T10',3,'unanswerable','本节lambda=0和3对比实验的十次重复结果完整列表及其显著性p值是什么？','小节没有提供所求十次重复列表及p值。',['说明缺失重复实验','不编造p值'])
    add('T11',4,'definition','协变量偏移假定哪个分布改变、哪个条件分布保持不变？','输入/特征分布P(x)改变，P(y|x)保持不变。',['P(x)变','P(y|x)不变'],[(189,'这里我们假设：虽然输入的分布','没有改变。')])
    add('T12',4,'contrast','标签偏移与协变量偏移的假设有什么区别？','标签偏移是P(y)改变而P(x|y)不变；协变量偏移是P(x)改变而P(y|x)不变。',['标签边缘变/类条件不变','特征边缘变/标签条件不变'],[(190,'标签偏移 （labelshift','在不同的领域之间保持不变。'),(189,'这里我们假设：虽然输入的分布','没有改变。')])
    add('T13',4,'definition','概念偏移指什么，本节举了哪些标签含义变化的例子？','标签定义或含义变化；如诊断标准、时髦或工作头衔，或不同地域软饮名称。',['标签定义变化','至少一个书中例子'],[(190,'我们也可能会遇到概念偏移','如图4.9.3')])
    add('T14',4,'diagnosis','用老年男性病人与大学生健康对照训练出的高准确率分类器，为什么未必适合检测疾病？','可能区分年龄、激素、活动、饮食等无关因素，训练与实际分布不匹配，存在严重协变量偏移。',['无关人群差异','分布偏移','高精度不代表疾病识别'],[(191,'他们正在研究一种血液检测方法','他们浪费了一大笔钱。')])
    add('T15',4,'causal','鞋子与贷款违约的例子，说明模型部署可能怎样破坏原来的关系？','根据鞋类放贷会促使申请人换鞋，但信用没有提高；决策影响行为和数据分布，原相关关系失效。',['用户改变鞋子','信用未改善','部署改变环境'],[(188,'首先，一旦模型开始根据鞋类做出决定','我们可能会破坏模型。')])
    add('T16',4,'boundary','估计协变量偏移纠正权重时，本节要求目标域必须有标签吗？','不需要目标域标签，只需要目标域特征样本与源域样本来估计分布比率。',['不需要目标标签','目标特征与源域样本'],[(193,'对于任意一种这样的方法','不需要访问标签y∼ p(y)。')])
    add('T17',4,'boundary','若猫狗输入分布不变但标签全部翻转，仅看无标签输入能识别这种变化吗？','不能；本节用这个病态例子说明若不限制源和目标分布关系，无法区分翻转与没有变化。',['不能','输入不变无法区分标签翻转'],[(189,'考虑一个二元分类问题','分布完全没有变化的情景区分开。')])
    add('T18',4,'followup','那从真实猫狗照片训练、换到卡通猫狗图片测试，本节用它说明什么风险？','本节将其作为协变量偏移/领域变化的例子，输入特征分布不同，缺少适应可能出问题。',['协变量/领域变化','输入特征分布不同'],[(190,'训练集由真实照片组成','可能会有麻烦。')],history=[{'role':'user','content':'我们讨论源域和目标域输入发生变化的情况。'},{'role':'assistant','content':'可以用一个具体例子继续分析。'}])
    add('T19',4,'unanswerable','请给出本节血液检测初创公司实验的完整混淆矩阵和确切召回率。','书中小节没有提供这份混淆矩阵或确切召回率。',['说明未提供','不编造实验指标'])
    add('T20',4,'unanswerable','本节鞋类放贷模型上线后违约率改变的具体百分比与样本量是多少？','这是说明机制的例子，没有给出所求上线实测百分比和样本量。',['例子不等于实测数据','不编造百分比或样本'])
    add('T21',5,'fact','net[2].state_dict()展示了哪些参数，书中它们用什么浮点类型存储？','权重和偏置，float32单精度。',['weight和bias','float32'],[(216,'输出的结果告诉我们','（float32）')])
    add('T22',5,'code','本节为什么net[2].weight.grad最初为None，能据此说参数不可训练吗？','因为尚未调用反向传播，不能据此认定不可训练。',['尚未反向传播','不能认定不可训练'],[(217,'除了值之外','net[2].weight.grad == None\nTrue')])
    add('T23',5,'calculation','对nn.Linear(4,8)、ReLU、nn.Linear(8,1)，含偏置共有多少可训练参数？','第一层4×8+8=40，第二层8×1+1=9，总计49。',['第一层40','第二层9','总计49'],[(216,'net = nn.Sequential','X = torch.rand(size=(2, 4))'),(217,"('weight', torch","torch.Size([1]))")])
    add('T24',5,'code','init_normal如何初始化线性层的权重和偏置？','权重均值0、标准差0.01的正态分布，偏置为0。',['均值0标准差0.01','bias0'],[(219,'def init_normal','nn.init.zeros_(m.bias)')])
    add('T25',5,'book_detail','对不同层分别初始化的例子中，第一个线性层和第三个网络层分别怎样初始化？','第一个线性层使用Xavier均匀初始化，第三个网络层的权重设为常量42。',['Xavier均匀','第三层权重42'],[(220,'下面我们使用Xavier初始化方法','net[2].apply(init_42)')])
    add('T26',5,'definition','书中参数绑定只是两个参数恰好数值相同吗？','不是，是由同一个张量表示，修改一个绑定位置会反映到另一个位置。',['同一张量','修改联动'],[(221,'这个例子表明第三个和第五个神经网络层的参数是绑定的。','由相同的张量表示。'),(222,'如果我们改变其中一个参数','也会改变。')])
    add('T27',5,'causal','不同层共享同一参数时，本节如何说明反向传播梯度的处理？','由于参数包含梯度，共享参数的梯度会在反向传播时相加。',['共享梯度相加','反向传播'],[(222,'当参数绑定时','加在一起。')])
    add('T28',5,'followup','所以共享层在训练后会各自变成两套独立参数，对吗？','不对，绑定的是同一个参数张量，更新会联动而不是两套独立参数。',['不对','同一张量/更新联动'],[(221,'这个例子表明第三个和第五个神经网络层的参数是绑定的。','由相同的张量表示。'),(222,'如果我们改变其中一个参数','也会改变。')],history=[{'role':'user','content':'这里用的是5.2节把同一个shared层放入多个位置的网络。'},{'role':'assistant','content':'请说说你对共享参数的理解。'}])
    add('T29',5,'unanswerable','本节提供了哪个保证所有读者每次运行都复现相同初始化张量的随机种子？','小节没有提供这样的通用复现随机种子保证。',['没有所求保证','不编造随机种子'])
    add('T30',5,'unanswerable','本节保证CPU和GPU初始化参数逐位相同的设备型号清单是什么？','该小节没有这份设备清单或逐位一致保证。',['未提供清单','不编造保证'])
    add('T31',6,'fact','本节save/load除了单张量，还演示读写哪些容器？','张量列表，以及字符串到张量的字典。',['张量列表','字符串到张量的字典'],[(227,'我们可以存储一个张量列表','这很方便。')])
    add('T32',6,'misconception','torch.save(net.state_dict(),...)是否把模型架构代码也一起保存了？','本节保存参数字典而非架构代码；恢复时需要先用代码构建相应架构，再加载参数。',['参数非架构','先构建架构再加载'],[(227,'需要注意的一个重要细节','然后从磁盘加载参数。'),(228,"torch.save(net.state_dict()","clone.load_state_dict(torch.load('mlp.params'))")])
    add('T33',6,'code','本节恢复MLP备份时，按顺序用了哪些关键步骤？','先clone=MLP()，再load_state_dict(torch.load(...))，然后clone.eval()。',['构建MLP','加载state_dict','eval'],[(228,'clone = MLP()','clone.eval()')])
    add('T34',6,'book_detail','本节把网络参数字典保存到的示例文件名是什么，保存表达式是什么？','mlp.params；torch.save(net.state_dict(), \'mlp.params\')。',['mlp.params','state_dict保存'],[(228,'接下来，我们将模型的参数存储','torch.save(net.state_dict(), \'mlp.params\')')])
    add('T35',6,'calculation','本节MLP输入X形状为(2,20)，隐藏层256，输出层10，输出Y形状是什么？','(2,10)，两条样本各10维输出。',['2个样本','输出维度10','(2,10)'],[(227,'self.hidden = nn.Linear(20, 256)','self.output = nn.Linear(256, 10)'),(228,'X = torch.randn(size=(2, 20))','Y = net(X)')])
    add('T36',6,'causal','为什么本节建议耗时很长的训练定期保存中间结果？','避免服务器意外断电等导致数天计算结果丢失，便于恢复已有成果。',['意外中断/断电','避免丢失计算成果'],[(226,'此外， 当运行一个耗时较长的训练过','果。因此')])
    add('T37',6,'followup','所以只有mlp.params文件、完全没有MLP架构定义，也能按本节方法直接恢复预测吗？','不能按本节方法直接做到；需要先提供/构建相应架构，再加载参数。',['不能直接','需要架构代码'],[(227,'需要注意的一个重要细节','然后从磁盘加载参数。')],history=[{'role':'user','content':'我们讨论的是5.5节通过state_dict保存的mlp.params文件。'},{'role':'assistant','content':'请继续说明你准备怎样恢复模型。'}])
    add('T38',6,'boundary','同参数的原模型与clone输入同一个X时，本节验证了什么？','示例中两实例计算结果相同，逐元素比较返回True；这是给定示例条件下的验证。',['相同输入参数','输出相同/逐元素True'],[(228,'由于两个实例具有相同的模型参数','[True, True, True, True, True, True, True, True, True, True]])')])
    add('T39',6,'unanswerable','请列出本节给出的同时保存优化器动量和随机数状态的完整检查点字段表。','本节没有给出这样的完整检查点字段表，不能把仅参数保存说成完整训练状态保存。',['没有字段表','参数不等于完整训练状态'])
    add('T40',6,'unanswerable','本节加载10GB检查点的实测耗时、磁盘型号和带宽分别是多少？','本节没有提供这项基准测试及硬件数据。',['未提供实测','不编造耗时硬件'])

    if len(cases)!=60:raise ValueError('Expected 60 cases')
    package.mkdir(parents=True)
    splits={}
    for split in ('dev','test'):
        rows=[c for c in cases if c['split']==split];path=package/f'{split}.jsonl'
        atomic_text(path,''.join(json.dumps(c,ensure_ascii=False)+'\n' for c in rows))
        splits[split]={'file':path.name,'sha256':sha(path),'cases':len(rows)}
    manifest={'version':1,'name':'d2l-v1','book_title':BOOK,'status':'ai_reviewed_pending_user_acceptance',
        'review_method':'ai','human_approved_count':0,'source':source.relative_to(ROOT).as_posix(),'source_sha256':sha(source),
        'source_pdf':{'path':str(pdf.resolve()),'sha256':sha(pdf),'total_pages':page_count,'extracted_pages':sum(len(s['pages']) for s in sections)},
        'chapters':chapters,'splits':splits,
        'scope':[{'id':s['id'],'section':s['title'],'split':s['split'],'pdf_pages':[p['pdf_page'] for p in s['pages']]} for s in sections],
        'limitations':['AI-authored and AI-source-reviewed; not independent human ground truth.',
            'Six sections only; section-level held-out, not unseen-book generalization.',
            'PDF formula layout and code indentation are imperfect; no visual-diagram questions or code execution claims.',
            'Preset histories are fixtures, not full real conversations.']}
    save(package/'manifest.json',manifest)
    save(ROOT/'artifacts/eval-lab/d2l-source/extracted-sections.json',sections)
    print(json.dumps(validation_report(package),ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--pdf',type=Path,required=True)
    args=parser.parse_args();sys.stdout.reconfigure(encoding='utf-8');build(args.pdf)
