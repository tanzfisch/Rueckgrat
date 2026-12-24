import re

# English word lists: the shape of a message as a whole, without a model (#197, t463: measured on laya_tune/dataset.jsonl)
LIST_ITEM = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s*\S", re.MULTILINE)
SEQUENCE = re.compile(r"\b(?:first(?:ly)?|then|after that|afterwards|next|finally|lastly|at the end|in the end"
                      r"|once (?:done|that is done)|and then)\b", re.IGNORECASE)
WORK_KINDS = {      # kinds of work a message asks for, a job asks for several
    "research": r"research|look (?:\w+ )?up|find out|search|go through|investigate|do the research|market research",
    "find": r"find|collect|gather|pick|compare",
    "write": r"write|draft|compose|summari[sz]e|create a structure|outline",
    "build": r"build|code|program|develop|implement|set up",
    "make": r"create|make|design|generate|plan",
    "convert": r"turn (?:\w+ ){0,4}into|convert|read (?:\w+ ){0,3}into|narrate|record",
    "deliver": r"save|put (?:\w+ ){0,4}(?:in|into)|give me|send|download|export|spawn",
}
DELIVERABLES = {    # kinds of things a message asks to get
    "file": r"files?|document|markdown|csv|pdf|word|table|spreadsheet",
    "audio": r"audio(?:\s?book)?|audiobook|mp3|podcast|recording",
    "long": r"book|novel|chapters?|report|guide|newsletter|itinerary|business plan|script|essay",
    "code": r"app|game|website|api|backend|database|program|project",
    "link": r"download link|link",
}
WORK_PATTERNS = {kind: re.compile(rf"\b(?:{words})\b", re.IGNORECASE) for kind, words in WORK_KINDS.items()}
DELIVERABLE_PATTERNS = {kind: re.compile(rf"\b(?:{words})\b", re.IGNORECASE) for kind, words in DELIVERABLES.items()}
IMPERATIVE = re.compile(r"(?:^|[.!?:;\n]\s*|\b(?:and|then|please)\s+)(?:" + "|".join(WORK_KINDS.values()) + r")\b", re.IGNORECASE)
QUESTION_END = re.compile(r"\?\s*$")

# #233 the same shape words in other languages (de, vi, pl, zh, hi, es, fr, bn, pt, ru), counted in addition to the English
# ones. verb stems match their forms (\w*). Chinese has no word borders, so its words match anywhere
SEQUENCE_OTHER = re.compile(
    r"\b(?:zuerst|dann|danach|anschließend|anschliessend|schließlich|zum schluss|am ende"
    r"|najpierw|potem|następnie|później|na koniec|w końcu"
    r"|d'abord|ensuite|puis|après cela|enfin|finalement"
    r"|primero|luego|después|a continuación|finalmente|por último"
    r"|primeiro|depois|em seguida|por fim"
    r"|trước tiên|sau đó|tiếp theo|cuối cùng"
    r"|сначала|затем|потом|после этого|в конце|наконец"
    r"|पहले|फिर|उसके बाद|अंत में)\b"
    r"|首先|然后|接着|之后|最后",
    re.IGNORECASE)
WORK_KINDS_OTHER = {
    "research": r"\b(?:recherchier\w*|nachforsch\w*|untersuch\w*|herausfind\w*|zbadaj|zbad\w*|wyszuk\w*|poszuk\w*"
                r"|recherche[rz]?\w*|renseigne\w*|investiga\w*|averigua\w*|busca\w*|pesquis\w*|procura\w*"
                r"|nghiên cứu|tìm hiểu|tra cứu|исследу\w*|выясни\w*|узнай\w*|поищ\w*|खोज\w*|पता लगा\w*|অনুসন্ধান)\b"
                r"|(?:schau|sieh)\w*\b.{0,40}\bnach\b|研究|调查|查找|搜索",
    "find": r"\b(?:samm\w*|vergleich\w*|wähl\w*|znajdź|znajd\w*|zbierz\w*|porówn\w*|wybierz\w*|trouv\w*|rassembl\w*"
            r"|compar(?:a|as|ad|ar|ando|ativa)\b|compar(?:ez|er|ons)\b|choisis\w*|encuentr\w*|recopil\w*|encontra\w*|reún\w*|tìm|thu thập|so sánh|chọn"
            r"|найди\w*|найд\w*|собери\w*|сравни\w*|выбери\w*|ढूंढ\w*|तुलना)\b|找到|收集|比较|对比|选择",
    "write": r"\b(?:schreib\w*|verfass\w*|entwirf|entwerf\w*|fass\w*\s+zusammen|zusammenfass\w*|napisz|napisać|pisz\w*"
             r"|sporządź|podsum\w*|écris|écrire|écri\w*|rédige\w*|résumé\w*|escribe|escribir|redacta\w*|resum(?:e|en|es|ió|ir)\b"
             r"|escreva|escrever|redija|resum\w*|viết|soạn|tóm tắt|напиши\w*|написа\w*|составь\w*|состави\w*"
             r"|लिख\w*|লিখুন|লিখ)\b|写|撰写|总结|起草",
    "build": r"\b(?:bau\w*|programmier\w*|entwickl\w*|entwickel\w*|implementier\w*|richt\w*\s+ein|zbuduj\w*|zbudowa\w*"
             r"|zaprogram\w*|stwórz|utwórz|construis|construire|développe\w*|programme\w*|construye|construir|desarrolla\w*"
             r"|construa|desenvolva\w*|xây dựng|lập trình|phát triển|построй\w*|создай\w*|разработай\w*|запрограммируй\w*"
             r"|बनाओ|तैयार कर\w*)\b|编写|开发|构建|搭建|编程",
    "make": r"\b(?:erstell\w*|erzeug\w*|mach(?:e|st|t|en)?\b|gestalt\w*|generier\w*|plan(?:e|st|t|en)\b|stwórz|utwórz|przygotuj\w*|zaplanuj\w*"
            r"|crée[ersz]?\b|créer|créé\w*|génère\w*|générer|conçois|planifie\w*|cre(?:a|e|ar|en|ad)\b|gener(?:a|e|ar|en|ad)\b|diseña\w*|planifica\w*|crie|gere|planej\w*"
            r"|tạo|thiết kế|lên kế hoạch|сделай\w*|подготовь\w*|сгенерируй\w*|बना\w*)\b|生成|制作|设计|创建|计划",
    "convert": r"\b(?:wandl\w*\s+\w+\s+in|umwand\w*|konvertier\w*|vorles\w*|nimm\w*\s+auf|aufnehm\w*|zamień\w*|przekształ\w*"
               r"|przekonwertuj\w*|transforme\w*|convertis|converti\w*|convierte|convierte\w*|convierta\w*|chuyển\w*"
               r"|đọc\s+\w+\s+thành|преврати\w*|преобразуй\w*|конвертируй\w*|озвучь\w*)\b|转换|转化|朗读",
    "deliver": r"\b(?:speicher\w*|schick\w*|gib\s+mir|geb\w*\s+mir|lade\w*\s+\w*\s*herunter|herunterlad\w*|exportier\w*"
               r"|zapisz\w*|wyślij\w*|daj\s+mi|pobierz\w*|enregistre\w*|envoie\w*|donne-moi|donne\s+moi|télécharge\w*"
               r"|guarda\w*|envía\w*|envíame|dame|descarga\w*|salve\w*|envie\w*|me\s+dê|baixe\w*|lưu|gửi|cho\s+tôi|tải\s+về"
               r"|сохрани\w*|отправь\w*|дай\s+мне|скачай\w*|भेज\w*|मुझे\s+दो)\b|保存|发送|给我|下载|发给我",
}
DELIVERABLES_OTHER = {
    "file": r"\b(?:datei\w*|dokument\w*|tabelle\w*|plik\w*|plików|dokument\w*|tabel\w*|fichier\w*|tableau\w*|archivo\w*"
            r"|fichero\w*|tabla\w*|arquivo\w*|documento\w*|tabela\w*|tệp|tài liệu|bảng|файл\w*|документ\w*|таблиц\w*"
            r"|फ़ाइल|दस्तावेज़)\b|文件|文档|表格",
    "audio": r"\b(?:hörbuch|hörbücher|audiobook\w*|aufnahme\w*|książk\w*\s+audio|nagrani\w*|livre\s+audio|enregistrement\w*"
             r"|audiolibro\w*|grabación\w*|audiolivro\w*|gravação\w*|sách\s+nói|аудиокниг\w*|аудио|запись)\b|有声书|音频|录音",
    "long": r"\b(?:buch|bücher|kapitel\w*|bericht\w*|ratgeber\w*|reiseführer|aufsatz|książk\w*|rozdział\w*|raport\w*"
            r"|przewodnik\w*|livre\w*|chapitre\w*|rapport\w*|guide\w*|libro\w*|capítulo\w*|informe\w*|guía\w*|relatório\w*"
            r"|livro\w*|sách|báo cáo|hướng dẫn|книг\w*|глав\w*|отчёт\w*|отчет\w*|доклад\w*|किताब|रिपोर्ट)\b|书|报告|指南|章节|小说",
    "code": r"\b(?:anwendung\w*|spiel\w*|webseite\w*|website\w*|datenbank\w*|programm(?:e|en|s)?\b|projekt\w*|aplikacj\w*|gr(?:a|y|ę|ze|ami|ach)\b"
            r"|stron\w*\s+internetow\w*|baz\w*\s+danych|projekt\w*|jeu|site\s+web|base\s+de\s+données|projet\w*|aplicación\w*"
            r"|juego\w*|sitio\s+web|proyecto\w*|aplicativo\w*|jogo\w*|projeto\w*|ứng dụng|trò chơi|trang web|dự án"
            r"|приложени\w*|игр\w*|сайт\w*|программ\w*|проект\w*)\b|应用程序|游戏|网站|程序|项目|数据库",
    "link": r"\b(?:download-?link\w*|herunterlade-?link\w*|lien\s+de\s+téléchargement|enlace\s+de\s+descarga|link\s+tải"
            r"|ссылк\w*\s+для\s+скачивания|लिंक)\b|下载链接|链接",
}
WORK_PATTERNS_OTHER = {kind: re.compile(words, re.IGNORECASE) for kind, words in WORK_KINDS_OTHER.items()}
DELIVERABLE_PATTERNS_OTHER = {kind: re.compile(words, re.IGNORECASE) for kind, words in DELIVERABLES_OTHER.items()}
# a clause that starts with a work verb of another language. Chinese verbs start a clause without a border
IMPERATIVE_OTHER = re.compile(
    r"(?:^|[.!?:;\n]\s*|\b(?:und|dann|bitte|i|potem|proszę|et|puis|y|luego|por favor|e|depois|và|sau đó|и|потом|пожалуйста|और|फिर)\s+)(?:"
    + "|".join(WORK_KINDS_OTHER.values()) + r")",
    re.IGNORECASE)


class MessageShape:
    """the shape of a whole message, counted in code: the steps it lists, the kinds of work and deliverables it asks for,
    its imperatives and sequence words. complexity() tells a job of several steps (research, write, turn into audio, give
    the link) from a long but simple message (a story, a pasted email, a long question)"""

    def __init__(self, text: str):
        text = text or ""
        self._words = len(text.split())
        self._steps = len(LIST_ITEM.findall(text))
        self._sequence_words = len(SEQUENCE.findall(text)) + len(SEQUENCE_OTHER.findall(text))
        self._work_kinds = frozenset(kind for kind, pattern in WORK_PATTERNS.items() if pattern.search(text)) | \
            frozenset(kind for kind, pattern in WORK_PATTERNS_OTHER.items() if pattern.search(text))
        self._imperatives = len(IMPERATIVE.findall(text)) + len(IMPERATIVE_OTHER.findall(text))
        self._deliverables = frozenset(kind for kind, pattern in DELIVERABLE_PATTERNS.items() if pattern.search(text)) | \
            frozenset(kind for kind, pattern in DELIVERABLE_PATTERNS_OTHER.items() if pattern.search(text))
        self._asks_question = bool(QUESTION_END.search(text.strip()))

    def words(self) -> int:
        return self._words

    def steps(self) -> int:
        """the numbered and bulleted lines"""
        return self._steps

    def sequence_words(self) -> int:
        """first, then, after that, finally ..."""
        return self._sequence_words

    def work_kinds(self) -> frozenset:
        """the kinds of work asked for: research, find, write, build, make, convert, deliver"""
        return self._work_kinds

    def imperatives(self) -> int:
        """clauses that start with a work verb"""
        return self._imperatives

    def deliverables(self) -> frozenset:
        """the kinds of things asked for: file, audio, long (a book, a report ...), code, link"""
        return self._deliverables

    def asks_question(self) -> bool:
        """the message ends with a question: it asks rather than orders"""
        return self._asks_question

    def complexity(self) -> float:
        """0..1, how much of a job of several steps the message describes. jobs scored 0.31-1.0, long but simple messages
        at most 0.31 (t463)"""
        kinds = len(self._work_kinds)
        score = 0.25 * min(kinds, 4) / 4 * (2 if kinds >= 3 else 1)
        score += 0.15 * min(self._imperatives, 3) / 3
        score += 0.15 * min(len(self._deliverables), 3) / 3
        score += 0.10 * min(self._sequence_words, 2) / 2
        score += 0.10 * min(self._steps, 3) / 3
        score += 0.10 * min(self._words, 80) / 80
        if self._asks_question:
            score -= 0.25
        return round(max(0.0, min(1.0, score)), 3)
