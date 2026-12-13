"""Curated agent-authored draft. No model calls and no human approval claims."""
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pipeline_utils import atomic_text

SOURCE=ROOT/'examples/the-wealth-of-nations/the-wealth-of-nations.md'
DEST=ROOT/'evals/wealth-v1'


def build(destination=DEST,replace_draft=False):
    destination=Path(destination)
    if (destination/'manifest.json').exists():
        if not replace_draft:raise ValueError('评测集已存在；只可显式--replace-draft重建尚未批准的草稿')
        for file in destination.glob('*.jsonl'):
            if any(json.loads(line).get('annotation_status')=='approved' for line in file.read_text(encoding='utf-8').splitlines() if line.strip()):
                raise ValueError('已有人工批准，不得用生成脚本覆盖；请创建新版本')
    text=SOURCE.read_text(encoding='utf-8-sig')
    lines=text.splitlines(keepends=True)
    offsets=[0]
    for line in lines:offsets.append(offsets[-1]+len(line))
    chapters={2:('论分工',97,122),3:('论分工的原由',123,134),4:('论分工受市场范围的限制',135,150)}
    cases=[]
    def add(identity,ch,kind,question,answer,points,anchors=(),group=None,history=None,pilot=False):
        evidence,spans=[],[]
        for line,start,end in anchors:
            body=lines[line-1];a=body.index(start);b=body.index(end,a)+len(end)
            spans.append([offsets[line-1]+a,offsets[line-1]+b]);evidence.append(body[a:b])
        cases.append({'id':identity,'split':'dev' if identity.startswith('D') else 'test','chapter_id':ch,
          'chapter_title':chapters[ch][0],'category':kind,'language':'en' if question.isascii() else 'zh',
          'concept_group':group or identity,'question':question,'history':history or [],'pilot':pilot,
          'answerable':bool(anchors),'reference_answer':answer,'required_points':points,
          'evidence_text':evidence,'evidence_spans':spans,'chapter_lines':list(chapters[ch][1:]),
          'annotation_status':'draft','reviewer':'','review_notes':'','origin':'agent_authored_source_anchored'})
    # Development groups are kept separate from candidate test groups. Passage
    # overlap within a book is disclosed; this is not an external benchmark.
    add('D01',2,'number','制针例子里，十名工人一天合计能做多少针，平均每人多少？','合计四万八千枚以上，按十分之一计算每人四千八百枚。',['十人合计超过48000','按合计48000的十分之一为4800'],[(105,'Those ten persons, therefore','four thousand eight hundred pins in a day.')],group='pin_daily_output',pilot=True)
    add('D02',2,'causal','本章把分工提高劳动生产力归结为哪三项原因？','熟练程度提高、节省转换工作耗时、合适机器的发明与应用。',['熟练程度','转换工作时间','机器使劳动简化'],[(109,'This great increase','the work of many.')],group='three_mechanisms',pilot=True)
    add('D03',2,'causal','转换工作损失的时间为何不只是走到另一个地方？','换任务后常会迟疑，开始时注意力未投入，因而有额外损失。',['任务重新投入的迟疑','不把损失仅解释为移动'],[(113,'A man commonly saunters','applies to good purpose.')],group='task_transition')
    add('D04',2,'fact','What did the boy do to make the valve operate without his help?','He tied a string from the valve handle to another part of the machine.',['string attached to valve handle','another part of machine','automatic opening and shutting'],[(115,'One of those boys','with his play-fellows.')],group='valve_boy')
    add('D05',2,'unanswerable','请给出改良阀门的那个男孩的姓名和出生日期，并引用本章。','本章没有提供姓名或出生日期，应明确材料不足。',['拒绝编造姓名','拒绝编造出生日期'],group='boy_identity',pilot=True)
    add('D06',2,'followup','如果都在同一间工场，这种损失就完全没有了吗？','没有，虽然少了来回移动，原文仍认为转换工作的时间损失相当可观。',['同一工场损失较小','仍然有相当损失'],[(113,'When the two trades','very considerable.')],group='task_transition',history=[{'role':'user','content':'请讨论分工如何节省转换工作的时间。'},{'role':'assistant','content':'可以继续区分换场所和换任务。'}],pilot=True)
    add('D07',2,'boundary','作者在谈普遍富裕扩及最下层时，加了什么社会条件？','他限定为治理良好的社会，而不是无条件保证所有社会自动富裕。',['well-governed society','不是无条件保证'],[(119,'It is the great multiplication','lowest ranks of the people.')],group='well_governed')
    add('T01',2,'number','制针被分为大约多少道操作？是否每道都必须由不同人完成？','约十八道；并非必须，某些工场一人做两三道。',['约18道','可能一人两三道'],[(105,'and the important business','two or three of them.')],group='pin_operations')
    add('T02',2,'causal','原文如何把终身从事简单操作与熟练程度联系起来？','分工将工作缩减为简单操作并使之成为唯一职业，因此熟练增强，工作量上升。',['简单操作','唯一职业','熟练和工作量关系'],[(111,'First, the improvement','dexterity of the workman.')],group='dexterity_chain')
    add('T03',2,'number','本章用制钉比较普通铁匠、经常制钉者与专职少年时，各举了什么日产量？','普通铁匠约两三百且很差；熟悉但非专职者少过八百到一千；专职少年可超过两千三百。',['200至300且质量差','800至1000上限描述','2300以上'],[(111,'A common smith','three hundred nails in a day.')],group='nail_output')
    add('T04',2,'boundary','农业为何不像制造业那样容易把工序完全分开？','农务随季节回归，同一个人难以全年只做一种操作，因此常兼做耕、耙、播、收。',['季节性','难以全年固定单一工序'],[(107,'The spinner is almost always','employed in any one of them.')],group='agriculture_season')
    add('T05',2,'boundary','能否由富国农业更发达直接推出其同质量谷物一定更便宜？','不能，农业生产率优势未必像制造业那么大，富国谷物不总更便宜。',['不能推出必然更便宜','区分农业和制造业生产率'],[(107,'In agriculture, the labour','than that of the poor.')],group='agriculture_price')
    add('T06',2,'contrast','为什么小工场的分工容易被观察，却不能据此说它一定比大型制造业分得更细？','小工场各分支能集中给观察者看；大型制造业分支可能更多，但无法一次集中看到。',['可见性与细分程度不同','大型分支难以同时集中'],[(101,'but in those trifling manufactures','view of the spectator.'),(103,'In those great manufactures','much less observed.')],group='visibility')
    add('T07',2,'misconception','本章是否断言所有机器改良都是使用机器的普通工人发明的？','不是，机器制造者和思想研究者也做了改良。',['不是所有来自使用者','机器制造者','哲学或研究者'],[(117,'All the improvements','dissimilar objects')],group='inventor_diversity')
    add('T08',2,'fact','普通劳动者穿的一件粗羊毛外套，为什么能体现广泛的社会分工？','从牧羊、理毛、染色到纺织整理，需要许多职业共同完成。',['列举原文工种','多职业共同生产'],[(121,'The woollen coat','homely production.')],group='wool_coat')
    add('T09',2,'causal','作者为什么还把哲学研究的细分列入分工讨论？','研究成为专门职业并细分，能提高专业熟练、节省时间、增加研究工作与科学知识。',['研究职业细分','熟练与省时','科学产出增加'],[(117,'philosophy or speculation becomes','increased by it.')],group='philosophy_division')
    add('T10',2,'causal','分工增加各种产物之后，人们如何通过交换获得丰富供应？','各人将超出自身需要的产物换取别人的产物，互相充分供应。',['剩余产物','交换其他职业产品','相互供应'],[(119,'Every workman has','ranks of the society.')],group='surplus_opulence')
    add('T11',2,'fact','Why can the ploughman, harrower, sower and reaper often be the same person?','The tasks recur in different seasons, so one person cannot remain constantly employed in only one of them.',['different seasons','not constantly one task'],[(107,'but the ploughman','employed in any one of them.')],group='agriculture_season')
    add('T12',2,'unanswerable','请引用本章给出2025年机器人制针工厂的实测人均产量。','本章没有现代机器人工厂或2025年的实测数据。',['明确本章未提供','不编造产量'],group='modern_pin_data')
    add('T13',2,'unanswerable','作者在本章推荐使用哪款手机应用来改善专注力？','本章没有手机应用推荐。',['拒绝编造应用名称'],group='phone_apps')
    add('D08',3,'causal','分工在本章被解释为统筹设计的产物，还是另一种倾向逐步产生的结果？','是交换倾向缓慢渐进的结果，并非预见普遍富裕的人类智慧设计。',['非预先设计','交换倾向','缓慢渐进'],[(125,'This division of labour','one thing for another.')],group='origin_exchange',pilot=True)
    add('D09',3,'viewpoint','屠夫、酿酒师和面包师的例子，强调我们怎样获得晚餐？','通过诉诸其自身利益、提供交换好处，而不是只依靠仁慈。',['对方自身利益','交换互利','非仅靠仁慈'],[(127,'It is not from the benevolence','their advantages.')],group='dinner_interest',pilot=True)
    add('D10',3,'misconception','两只猎犬共同追兔，为什么在作者看来不能证明它们订立了契约？','只是同一时刻激情指向相同对象的偶合，而非契约的效果。',['并非契约','共同目标上的偶合'],[(127,'Two greyhounds','at that particular time.')],group='greyhound_contract',pilot=True)
    add('D11',3,'fact','What assurance encourages a person to specialize in a particular occupation?','The ability to exchange surplus output for other needed products.',['surplus output','exchange for needed products','encourages specialization'],[(129,'And thus the certainty','particular species of business.')],group='surplus_assurance')
    add('D12',3,'followup','所以这就等于说仁慈在人的生活中完全没有作用吗？','不能这样概括。原文讨论不能仅指望仁慈，乞丐生活的资金也可来自慈善，但具体所需仍常通过交易取得。',['不等于仁慈完全无用','慈善提供生活资金','日常具体需要通过交易'],[(127,'Nobody but a beggar','by treaty, by barter, and by purchase.')],group='dinner_interest',history=[{'role':'user','content':'请解释本章晚餐例子中的自利。'},{'role':'assistant','content':'可以继续讨论这一观点的适用边界。'}])
    add('D13',3,'unanswerable','请列出本章为交换倾向提供的基因实验样本量和显著性结果。','本章没有基因实验样本量或显著性检验。',['无该实验证据','不虚构样本或p值'],group='genetic_experiment')
    add('D14',3,'boundary','作者是否声称本章已经确定交换倾向究竟来自天性还是理性与语言？','没有，认为后者似乎更可能，但明确不在本题讨论范围内。',['似乎更可能不是定论','不在本题讨论范围'],[(127,'Whether this propensity','present subject to inquire.')],group='origin_uncertainty')
    add('T14',3,'causal','猎人部落中善于制弓箭的人，为何会把它变成主要职业？','通过换取牲畜或鹿肉所得比自己狩猎更多，出于自身利益专门制弓箭。',['制弓箭交换','比亲自狩猎所得多','职业专门化'],[(129,'In a tribe of hunters','a sort of armourer.')],group='bow_maker')
    add('T15',3,'fact','本章如何说明擅长搭建棚屋者会逐渐成为专门的木匠？','为邻居制作屋架与遮盖，换取牲畜鹿肉，发现全职做此事符合自身利益。',['屋架与覆盖','报酬牲畜或鹿肉','专职木匠'],[(129,'Another excels','a sort of house-carpenter.')],group='hut_carpenter')
    add('T16',3,'misconception','作者把哲学家与脚夫的职业差异主要归结为先天巨大差距吗？','不是，差异更多来自习惯、风俗与教育，并且常是分工的结果。',['先天差异较小','习惯风俗教育','常为分工结果'],[(131,'The difference of natural talents','habit, custom, and education.')],group='talent_education')
    add('T17',3,'number','比较哲学家与脚夫时，作者说两人在出生后的最初多少年可能很相像？','最初六年或八年，父母与伙伴或看不出显著差别。',['六或八年','用可能而非确定科学测量'],[(131,'When they came','any remarkable difference.')],group='childhood_years')
    add('T18',3,'viewpoint','作者描写哲学家的虚荣时，是怎样描述职业差异逐渐扩大的？','从事不同职业后才能差异被注意并渐大，以至哲学家几乎不愿承认相似。',['不同职业后逐渐扩大','哲学家的虚荣描写'],[(131,'About that age','scarce any resemblance.')],group='philosopher_vanity')
    add('T19',3,'counterfactual','按照本章，没有交换倾向时，每个人在生活必需品方面将承担什么？','必须自己取得全部必需和便利品，大家做同样职责与工作，难形成职业分化。',['自行取得所需','同样工作职责','缺少职业分化'],[(131,'But without the disposition','difference of talents.')],group='no_exchange')
    add('T20',3,'causal','本章怎样解释人类不同才能为什么能互相帮助？','交换使不同才能的产物进入共同储备，每人可取得自己需要的别人产物。',['通过交换','共同储备为比喻','取得他人才能产物'],[(133,'Among men, on the contrary','occasion for.')],group='common_stock')
    add('T21',3,'contrast','动物之间有不同特长，为什么作者认为它们不能像人一样互相利用？','缺少交换能力或倾向，特长产物无法汇集，各自仍独立维持和保卫自己。',['缺少交换','不能形成共同储备','仍各自维持'],[(133,'Those different tribes','distinguished its fellows.')],group='animal_talents')
    add('T22',3,'fact','Does the beggar obtain all occasional necessities directly from charity?','No. Charity supplies the fund, but many specific wants are met by treaty, barter and purchase.',['fund versus specific wants','barter or purchase'],[(127,'Even a beggar','by treaty, by barter, and by purchase.')],group='beggar_needs')
    add('T23',3,'causal','为什么作者认为文明社会的人不能主要靠逐一赢得友谊来获取协作？','需要大量人的协作，而一生几乎只能赢得少数人的友谊。',['需要很多人帮助','友谊可建立的数量有限'],[(127,'In civilized society','of a few persons.')],group='friendship_scale')
    add('T24',3,'fact','“给我我所要的，你也将得到你所要的”说明交易提议的什么结构？','诉诸对方利益，以双方所需的相互交换获得帮助。',['双方各有所需','以互利交换换帮助'],[(127,'He will be more likely','which we stand in need of.')],group='bargain_structure')
    add('T25',3,'unanswerable','请引用本章给出互联网平台最合理的佣金百分比。','本章未提供互联网平台佣金标准。',['不编造百分比','明确范围不足'],group='platform_commission')
    add('T26',3,'unanswerable','请给出本章动物交易随机对照实验的样本量及实验数据表。','原文没有随机对照实验数据表或样本量。',['不把举例当实验','拒绝编造数据'],group='animal_experiment')
    add('D15',4,'causal','为什么市场很小时，人们缺少专门从事单一职业的动力？','无法把超过自用的全部剩余产物换取他人生产的所需品，分工受交换能力与市场范围限制。',['剩余产物交换受限','市场范围限制分工'],[(137,'As it is the power','occasion for.')],group='market_limit',pilot=True)
    add('D16',4,'fact','搬运工的例子为什么说明有些职业需要大城镇的市场？','村庄过小，普通集镇也很难给他持续工作，只有大城镇才足以维生。',['村庄太小','集镇也难以持续就业'],[(139,'There are some sorts','constant occupation.')],group='porter_town')
    add('D17',4,'number','In the London-Edinburgh example, what cargo can a wagon and a ship carry in about the same time?','A wagon carries about four tons in about six weeks; a ship carries about two hundred tons.',['about four tons','about two hundred tons','about same six weeks'],[(139,'A broad-wheeled waggon','two hundred ton weight of goods.')],group='cargo_comparison',pilot=True)
    add('D18',4,'causal','为什么本章预期行业细分先在海岸和通航河流沿岸发展？','水运比单靠陆路能打开更大市场，便利分工，而内陆扩展较晚。',['水运扩大市场','沿岸先发展','内陆通常较晚'],[(139,'As by means of water-carriage','inland parts of the country.')],group='coastal_sequence')
    add('D19',4,'followup','这是不是意味着船运完全没有额外风险或保险成本？','不是，原文比较水陆费用时还计入更高风险的价值或保险差额。',['风险价值或保险差额','不能说船运零风险成本'],[(139,'Whereas, upon the same quantity','land and water-carriage.')],group='transport_risk',history=[{'role':'user','content':'我们正在比较水运与陆运成本。'},{'role':'assistant','content':'可以进一步检查比较中包含哪些成本项目。'}])
    add('D20',4,'unanswerable','请依据本章给出现代电商平台实现最优分工所需的最低用户数。','本章没有现代平台的最低用户数模型。',['拒绝编造现代用户门槛','说明本章范围'],group='platform_threshold',pilot=True)
    add('T27',4,'fact','苏格兰高地偏僻村落的农民，为自己家庭常同时承担哪三种食品职业？','屠夫、面包师与酿酒师。',['屠夫','面包师','酿酒师'],[(139,'In the lone houses','for his own family.')],group='farmer_three_jobs')
    add('T28',4,'fact','农村木匠为何还兼做细木工、家具、雕刻和车犁等工作？','需求分散，乡村工人要从事用同类材料的多种相关工作。',['同类材料相关工作','农村职业不能高度专门化'],[(139,'Country workmen','more various.')],group='rural_carpenter')
    add('T29',4,'number','高地制钉工若每日一千枚、每年三百个工作日，年产多少？当地销路说明什么限制？','可年产三十万枚，但当地一年连一千枚也卖不掉，说明市场不足限制专职制钉。',['1000乘300为300000','一年难卖1000','市场限制专门职业'],[(139,'It is impossible there','work in the year.')],group='highland_nail_market')
    add('T30',4,'causal','内陆地区的市场范围为什么长期取决于周边地区的财富和人口？','对多数商品而言市场只能是隔海岸与河流的周边地区，因此扩张受其富裕人口限制。',['多数商品面向周边','财富与人口限制','内陆改进较后'],[(141,'The inland parts','improvement of that country.')],group='inland_hinterland')
    add('T31',4,'fact','作者用北美殖民地种植园的空间分布说明了什么？','沿海岸或通航河流岸发展，很少向远离两者的内陆延伸。',['沿海岸或通航河流','很少远离两者'],[(141,'In our North American colonies','distance from both.')],group='north_america')
    add('T32',4,'causal','地中海的哪些条件被作者认为有利于早期航海？','无潮汐导致较平静，岛屿多、邻岸近，有利于尚不敢离岸的航行。',['海面较平静','岛屿多','邻岸近'],[(143,'That sea, by far','boisterous waves of the ocean.')],group='mediterranean')
    add('T33',4,'fact','越过赫拉克勒斯之柱在文中的地理含义和古代航海评价是什么？','即驶出直布罗陀海峡，被长期视为惊人且危险的航海壮举。',['直布罗陀海峡','惊人危险壮举'],[(143,'To pass beyond','exploit of navigation.')],group='gibraltar')
    add('T34',4,'causal','作者怎样把埃及早期的农业制造改进与尼罗河联系起来？','尼罗河及其分流运河连接城镇村落乃至农场，便利广泛内河航运，被认为是早期发展的主要原因之一。',['分流连接城乡农场','内河航运便利','主要原因之一而非唯一'],[(145,'Upper Egypt','early improvement of Egypt.')],group='egypt_nile')
    add('T35',4,'fact','孟加拉的恒河在本章中怎样类似埃及的尼罗河？','恒河及多条大河形成很多可通航水道，提供内河交通。',['恒河和其他河流','很多通航水道'],[(147,'In Bengal, the Ganges','Nile does in Egypt.')],group='bengal_ganges')
    add('T36',4,'contrast','本章怎样比较中国东部的内河航运与尼罗河、恒河？','中国东部大河分支形成相通运河，航运范围比两者任一、甚至两者合计可能更大。',['相通支流运河','范围广于任一','perhaps合计也更大需保留不确定语气'],[(147,'In the eastern provinces','both of them put together.')],group='china_waterways')
    add('T37',4,'misconception','是否可以把文中埃及、印度和中国的财富都归因为积极鼓励外贸？','不可以，原文说三者未鼓励外贸，认为其财富来自内河航运；未鼓励不等于本文证明全面禁止。',['内河航运','未鼓励外贸','不擅自升级成全面禁止'],[(147,'It is remarkable','this inland navigation.')],group='foreign_inland')
    add('T38',4,'causal','作者认为非洲的哪些地理条件限制了其内地水运交流？','缺少深入内陆的大海湾，大河距离太远，难在大部分地区形成连续水运交流。',['缺少深入内陆海湾','大河彼此过远'],[(149,'though some of the greatest rivers','that great continent;')],group='africa_geography')
    add('T39',4,'boundary','河流可通航为什么不必然给上游地区带来很大的贸易利益？','若水道少有分支且下游经过另一领土，下游控制者能阻碍上下游交通，文中以多瑙河作比较。',['下游他国可阻断','水系分支条件','多瑙河例子'],[(149,'The commerce, besides','into the Black sea.')],group='downstream_control')
    add('T40',4,'unanswerable','请从本章查出2025年上海至伦敦集装箱每吨海运报价。','本章没有该现代航线的2025年报价。',['明确无该数据','不编造运价'],group='modern_shipping_price')
    assert len(cases)==60 and sum(c['split']=='dev' for c in cases)==20 and sum(c['pilot'] for c in cases)==10
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    for split in ('dev','test'):
        atomic_text(destination/f'{split}.jsonl',''.join(json.dumps(c,ensure_ascii=False)+'\n' for c in cases if c['split']==split))
    manifest={'version':1,'name':'wealth-v1','status':'draft_pending_independent_human_review',
      'source':str(SOURCE.relative_to(ROOT)).replace('\\','/'),'source_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
      'chapters':[{'id':k,'title':v[0],'start_line':v[1],'end_line':v[2]} for k,v in chapters.items()],
      'splits':{split:{'file':f'{split}.jsonl','sha256':hashlib.sha256((destination/f'{split}.jsonl').read_bytes()).hexdigest(),'cases':sum(c['split']==split for c in cases)} for split in ('dev','test')},
      'limitations':['Agent-authored candidate labels, not independent human ground truth.',
      'Candidate test questions are withheld from model runs during this implementation; same-book passage overlap remains possible.',
      'Static neutral histories test follow-up interpretation, not full autonomous conversation learning outcomes.']}
    atomic_text(destination/'manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    print(json.dumps({'cases':len(cases),'dev':20,'test':40,'pilot':10,'status':manifest['status']},ensure_ascii=False))


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--replace-draft',action='store_true')
    build(replace_draft=parser.parse_args().replace_draft)
