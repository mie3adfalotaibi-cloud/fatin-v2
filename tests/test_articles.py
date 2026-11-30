"""Official article texts from the institution's table: only approved rows enter, re-importing updates in place,
and an answer from that article shows the official text as its source."""
import csv
import dataclasses

import pytest

from fatin import articles
from tests.conftest import make_engine

HEAD = list(articles.COLUMNS.values())
SYSTEM = "نظام السجن والتوقيف"
TEXT_7 = "يودع ما يحمله المسجون من نقود أو أشياء ذات قيمة لدى إدارة السجن، ويسلم إليه عند الإفراج عنه بعد التوقيع بالاستلام."


def table(tmp_path, rows, name="a.csv", delimiter=","):
    p = tmp_path / name
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow(HEAD)
        for r in rows:
            w.writerow([r.get(h, "") for h in HEAD])
    return p


def row(article, text=TEXT_7, status="معتمد", **extra):
    return {"النظام": SYSTEM, "رقم المادة": article, "نص المادة": text, "حالة الاعتماد": status, **extra}


def test_only_approved_valid_rows_are_taken(tmp_path):
    p = table(tmp_path, [row("٧", **{"الباب أو الفصل": "الفصل الثاني", "تاريخ آخر تعديل": "1445/03/01",
                                       "رابط المصدر": "https://laws.boe.gov.sa/x", "اللائحة التنفيذية": "تُحفظ الأمانات في خزنة."}),
                         row("8", status="مسودة"), row("abc"), row("9", text="قصير"), row("7")], delimiter=";")
    parsed = articles.parse(articles.read_table(p))
    assert [(r.article, r.chapter, r.amended) for r in parsed.rows] == [(7, "الفصل الثاني", "1445/03/01")]  # Arabic digits read
    assert "اللائحة التنفيذية: تُحفظ الأمانات" in parsed.rows[0].text and "laws.boe.gov.sa" in parsed.rows[0].note
    assert len(parsed.pending) == 1 and "مسودة" in parsed.pending[0][1]
    assert [line for line, _ in parsed.errors] == [4, 5, 6]          # bad number, short text, duplicate of line 2


def test_cells_spanning_lines_are_read_whole(tmp_path):
    text = "يودع ما يحمله المسجون من نقود، أو أشياء ذات قيمة:\n1. لدى إدارة السجن.\n2. ويسلم إليه عند الإفراج \"عنه\"."
    p = table(tmp_path, [row(str(n), text=text) for n in range(1, 40)])
    parsed = articles.parse(articles.read_table(p))
    assert not parsed.errors and len(parsed.rows) == 39 and parsed.rows[5].text == text


def test_missing_headings_are_reported(tmp_path):
    p = tmp_path / "b.csv"
    p.write_text("النظام,نص المادة\nنظام,نص\n", encoding="utf-8")
    parsed = articles.parse(articles.read_table(p))
    assert not parsed.rows and "رقم المادة" in parsed.errors[0][1] and "حالة الاعتماد" in parsed.errors[0][1]


def test_import_is_idempotent_and_updates_in_place(store, tmp_path):
    p = table(tmp_path, [row("7")])
    assert articles.import_rows(store, articles.parse(articles.read_table(p))) == {"added": 1, "updated": 0, "same": 0}
    assert articles.import_rows(store, articles.parse(articles.read_table(p))) == {"added": 0, "updated": 0, "same": 1}
    p2 = table(tmp_path, [row("7", text=TEXT_7 + " وتحرر بذلك محضر.")], name="c.csv")
    assert articles.import_rows(store, articles.parse(articles.read_table(p2)))["updated"] == 1
    hits = store.kb_search("ما هي المادة (7) في نظام السجن والتوقيف", source="official")["rows"]
    assert len(hits) == 1 and hits[0]["answer"].endswith("محضر.") and hits[0]["flags"] == ["article_text"]
    assert len(store.kb_get(hits[0]["id"])["history"]) == 1          # the earlier text is kept in the history


def test_the_official_text_is_the_source_of_answers_from_that_article(store, tmp_path):
    articles.import_rows(store, articles.parse(articles.read_table(table(tmp_path, [row("7")]))))
    st = make_engine(store).current()
    s = st.kb.systems.index(SYSTEM)
    j = st.kb.article_text[(s, 7)]
    assert st.kb.entries[j].source == "official" and st.kb.entries[j].answer == TEXT_7
    from fatin.service import source_view
    assert source_view(st.kb, j) == {"label": "نص المادة 7", "text": TEXT_7, "article_text": True, "official": True}


def test_long_articles_are_searched_by_paragraph(store, tmp_path):
    text = ("الإجازة المرضية:\n"
            "أ- يستحق الفرد إجازة مرضية في مدة ثلاث سنوات قدرها ثلاثة أشهر بالراتب الفعلي وثلاثة أشهر بنصف الراتب الفعلي وثلاثة أشهر بربع الراتب.\n"
            "ب- يستحق الفرد الذي يصاب بجرح أو مرض أثناء عمله وبسببه إجازة مرضية قدرها اثنا عشر شهراً بالراتب الفعلي وستة أشهر بنصفه.\n"
            "ج- تحدد اللائحة التنفيذية أحكام منح الإجازات المرضية.\n"
            "المادة 53 مكرراً:\n"
            "يجوز منح الفرد إجازة للمدة اللازمة لأداء الامتحان الدراسي، بشرط أن يقدم ما يثبت أداء الامتحان ومدته.")
    parts = articles.passages(text)
    assert len(parts) >= 2 and all(body.startswith("الإجازة المرضية:") for _, body in parts[:-1])
    assert "الامتحان" in parts[-1][1] and not parts[-1][1].startswith("الإجازة المرضية")   # an added article stands alone
    articles.import_rows(store, articles.parse(articles.read_table(table(tmp_path, [row("53", text=text)]))))
    st = make_engine(store).current()
    pieces = [i for i, e in enumerate(st.kb.entries) if "article_part" in e.flags and e.article == 53 and e.source == "official"]
    assert len(pieces) == len(parts)
    whole = st.kb.entries[st.kb.article_of(pieces[0])]
    assert whole.answer == text and "article_text" in whole.flags            # the source shown is the whole article
    shorter = articles.parse(articles.read_table(table(tmp_path, [row("53", text=TEXT_7)], name="s.csv")))
    articles.import_rows(store, shorter)                                        # the article got shorter: fewer pieces
    st = make_engine(store).current()
    assert len([e for e in st.kb.entries if "article_part" in e.flags and e.article == 53 and e.source == "official"]) == 1


def test_cli_refuses_unknown_system_names(store, tmp_path, monkeypatch, capsys):
    from fatin import __main__ as cli
    monkeypatch.setattr(cli, "settings", dataclasses.replace(cli.settings, database_url=store.url))
    p = table(tmp_path, [row("7") | {"النظام": "نظام السجون والتوقيف"}])     # one letter off
    with pytest.raises(SystemExit):
        cli.main(["import-articles", str(p)])
    assert "غير موجودة" in capsys.readouterr().out
    cli.main(["import-articles", str(table(tmp_path, [row("7")], name="ok.csv")), "--dry-run"])
    assert '"dry_run": true' in capsys.readouterr().out
    assert not store.kb_search("", source="official")["rows"]          # a dry run changes nothing


def test_template_has_the_headings(tmp_path):
    p = tmp_path / "t.csv"
    articles.template(p)
    assert articles.read_table(p)[0].keys() == set(HEAD) or list(articles.read_table(p)[0].keys()) == HEAD
