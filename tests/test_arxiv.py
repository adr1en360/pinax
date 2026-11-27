from __future__ import annotations

from pinax.sources.arxiv import abstract_for_reader, parse_atom

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2401.00001v2</id>
    <updated>2026-01-02T10:00:00Z</updated>
    <published>2026-01-01T09:00:00Z</published>
    <title>A  Paper with
      wrapped   title</title>
    <summary>Short abstract
      on two lines.</summary>
    <author><name>Ada One</name></author>
    <author><name>Bob Two</name></author>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2401.00002v1</id>
    <published>2026-01-03T09:00:00Z</published>
    <title>Second paper</title>
    <summary>Another abstract.</summary>
  </entry>
  <entry>
    <title>no id, must be skipped</title>
  </entry>
</feed>
"""


def test_parse_atom_reads_id_version_and_authors():
    entries = parse_atom(FEED)
    assert len(entries) == 2
    first = entries[0]
    assert first["arxiv_id"] == "2401.00001"
    assert first["version"] == 2
    assert first["title"] == "A Paper with wrapped title"
    assert first["summary"] == "Short abstract on two lines."
    assert first["authors"] == ["Ada One", "Bob Two"]
    assert first["published_at"].year == 2026


def test_parse_atom_handles_single_author_and_version_one():
    second = parse_atom(FEED)[1]
    assert second["version"] == 1
    assert second["authors"] == []


def test_abstract_truncates_and_strips_zero_width():
    from pinax.models import RawItem, Source

    item = RawItem(
        source=Source.ARXIV,
        source_id="x",
        title="t",
        content="\u200bhello world",
    )
    text = abstract_for_reader(item, max_chars=5)
    assert text.startswith("hello")
    assert "truncated at 5 characters" in text
    assert "\u200b" not in text
