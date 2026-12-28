"""Made-up documents a few pages long, with facts scattered through them, and what
might be said in a meeting that asks for each. Nothing here is about anyone real.
"""
import random

# A passage is 800 characters and the next one starts 680 further on. A fact put
# `LATE` characters into a passage is past the 400 that are sent from its start.
STRIDE = 680
LATE = 520

FILLER = {
    "ja": [
        "定例の打ち合わせは毎週火曜の午前に行い、議事録は当日中に共有する。",
        "各担当は前日までに進み具合を一覧表へ記入しておく。",
        "資料の版が複数ある場合は、日付の新しいものを正とする。",
        "予算に関する相談は、まず所属の責任者に声をかける。",
        "会議室の予約は社内の予約表から行い、使わなくなったら取り消す。",
        "新しく参加した人には、最初の週に全体の流れを説明する。",
        "決まったことと宿題は分けて書き、期限のない宿題は残さない。",
        "外部に送る文書は、送付前にもう一人が読み合わせる。",
        "日程の調整で迷ったときは、早めに全員へ候補を出す。",
        "机の配置換えは年度の切り替わりにまとめて実施する。",
        "困りごとは小さいうちに共有し、一人で抱え込まない。",
        "振り返りでは良かった点と直したい点を一つずつ挙げる。",
    ],
    "zh": [
        "例会安排在每周二上午，会议纪要当天发给大家。",
        "各负责人请在前一天把进展填到表格里。",
        "资料有多个版本时，以日期最新的一份为准。",
        "有关预算的问题，请先和所在部门的主管沟通。",
        "会议室在内部系统里预订，不用了请及时取消。",
        "新加入的同事，第一周会有人介绍整体流程。",
        "决定事项和待办分开记录，待办一定要写期限。",
        "对外发送的文件，发出前请另一位同事再看一遍。",
        "时间定不下来的时候，尽早给所有人几个备选。",
        "办公座位的调整统一放在年度交接时进行。",
        "遇到困难尽早说出来，不要一个人扛着。",
        "复盘时各说一条做得好的和一条要改的。",
    ],
    "en": [
        "The weekly meeting is on Tuesday morning and the notes go out the same day. ",
        "Each owner fills in progress on the shared sheet the day before. ",
        "Where a document has several versions, the latest date wins. ",
        "Questions about budget go to the head of your team first. ",
        "Book meeting rooms in the internal calendar and cancel what you will not use. ",
        "New joiners get a walk through of the whole process in their first week. ",
        "Write decisions apart from action items, and give every item a date. ",
        "A second person reads anything that leaves the company before it is sent. ",
        "When a date is hard to settle, offer everyone a few options early. ",
        "Desk moves are done together at the turn of the year. ",
        "Raise problems while they are small and do not sit on them alone. ",
        "In the retrospective each person names one good thing and one to fix. ",
    ],
}

# name: [(passage number, how far into it, the fact)]
DOCUMENTS = {
    "ja": {
        "開発計画.txt": [
            (0, 60, "正式版のリリース日は3月18日に決定した。"),
            (2, LATE, "負荷試験は2月の第2週に実施し、同時接続500人を目標にする。"),
            (4, LATE, "ログイン画面の改修は佐藤さんが担当する。"),
            (6, 200, "旧サーバーは9月末で停止する。"),
        ],
        "購買と予算.txt": [
            (1, LATE, "来期の広告予算は480万円を上限とする。"),
            (3, 100, "クラウドの利用料は月額22万円で見積もっている。"),
            (5, LATE, "検査装置の納期は発注から6週間かかる。"),
        ],
        "サポート方針.txt": [
            (1, 80, "解約の理由で最も多いのは請求書の分かりにくさである。"),
            (3, LATE, "返金は購入後30日以内の申し出であれば受け付ける。"),
            (5, LATE, "問い合わせの一次回答は24時間以内を目標にする。"),
        ],
    },
    "zh": {
        "开发计划.txt": [
            (0, 60, "正式版定于3月18日发布。"),
            (2, LATE, "压力测试安排在2月第二周，目标是同时在线500人。"),
            (4, LATE, "登录页面的改版由王敏负责。"),
            (6, 200, "旧服务器将在9月底停用。"),
        ],
        "采购与预算.txt": [
            (1, LATE, "下季度的广告预算上限为48万元。"),
            (3, 100, "云服务费用估计每月2.2万元。"),
            (5, LATE, "检测设备从下单到交货需要6周。"),
        ],
        "客服政策.txt": [
            (1, 80, "客户退订最主要的原因是账单看不懂。"),
            (3, LATE, "购买后30天内提出的退款申请予以受理。"),
            (5, LATE, "咨询的首次回复目标是24小时以内。"),
        ],
    },
    "en": {
        "release plan.txt": [
            (0, 60, "The public release is set for 18 March. "),
            (2, LATE, "Load testing runs in the second week of February, aiming at 500 concurrent users. "),
            (4, LATE, "Priya owns the redesign of the sign-in screen. "),
            (6, 200, "The old servers are switched off at the end of September. "),
        ],
        "purchasing.txt": [
            (1, LATE, "Next quarter's advertising budget is capped at 48,000 dollars. "),
            (3, 100, "Cloud hosting is estimated at 2,200 dollars a month. "),
            (5, LATE, "The inspection machine ships six weeks after the order. "),
        ],
        "support policy.txt": [
            (1, 80, "Most cancellations come from invoices that customers cannot follow. "),
            (3, LATE, "Refunds are accepted when requested within 30 days of purchase. "),
            (5, LATE, "A first reply to an enquiry is due within 24 hours. "),
        ],
    },
}

# What is said, and the words of the fact it is after.
ASKED = {
    "ja": [
        ("リリース日はいつになりましたか。", "3月18日"),
        ("負荷試験はいつやる予定でしたっけ。", "2月の第2週"),
        ("ログイン画面の改修は誰が担当ですか。", "佐藤さん"),
        ("旧サーバーはいつ停止しますか。", "9月末"),
        ("広告の予算はいくらになりますか。", "480万円"),
        ("クラウドの利用料は月にどれくらいですか。", "22万円"),
        ("検査装置の納期を教えてください。", "6週間"),
        ("解約が多いのはどういう理由でしょう。", "請求書"),
        ("返金はいつまで受け付けていますか。", "30日以内"),
        ("問い合わせにはどのくらいで回答しますか。", "24時間以内"),
    ],
    "zh": [
        ("正式版什么时候发布？", "3月18日"),
        ("压力测试是哪一周做？", "2月第二周"),
        ("登录页面改版是谁负责的？", "王敏"),
        ("旧服务器什么时候停用？", "9月底"),
        ("下季度的预算是多少？", "48万元"),
        ("云服务一个月要花多少钱？", "2.2万元"),
        ("检测设备多久能交货？", "6周"),
        ("客户为什么退订？", "账单"),
        ("退款是在几天内可以申请？", "30天内"),
        ("咨询要在多长时间内回复？", "24小时"),
    ],
    "en": [
        ("When is the public release?", "18 March"),
        ("Which week are we doing the load testing?", "second week of February"),
        ("Who is redesigning the sign-in screen?", "Priya"),
        ("When do the old servers get switched off?", "end of September"),
        ("What is the advertising budget for next quarter?", "48,000"),
        ("How much does cloud hosting cost each month?", "2,200"),
        ("How long until the inspection machine ships after we order?", "six weeks"),
        ("Why are customers cancelling?", "invoices"),
        ("Until when do we accept refunds?", "30 days"),
        ("How quickly must we reply to an enquiry?", "24 hours"),
    ],
}

# Small talk that nothing in the documents answers.
UNRELATED = {
    "ja": ["それはどうでしょうか。", "今日はいい天気ですね。"],
    "zh": ["这个我们怎么看呢？", "今天天气真好啊。"],
    "en": ["What do you think about it?", "Lovely weather today."],
}


def build(lang, facts, seed):
    """One document: filler up to each fact's place, then the fact."""
    pick, text = random.Random(seed), ""
    for passage, into, fact in facts:
        while len(text) < passage * STRIDE + into:
            text += pick.choice(FILLER[lang])
            if pick.random() < 0.15:
                text += "\n"
        text += fact
    for _ in range(12):
        text += pick.choice(FILLER[lang])
    return text


def documents(lang):
    return {name: build(lang, facts, f"{lang}{i}") for i, (name, facts) in enumerate(DOCUMENTS[lang].items())}
