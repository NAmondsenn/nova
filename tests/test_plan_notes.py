"""
Plan Notes Test
Naming plan files and laying out plan notes, whatever the title says.
"""

import os
from datetime import date, datetime

from voice_assistant.plan_notes import MOST_SLUG, free_name, list_plans, read_plan, render, slug


def test_slug_folds_and_cuts():
    assert slug("Garage shelving") == "garage-shelving"
    assert slug("Café: plans & ideas!") == "cafe-plans-ideas"
    assert slug("../../etc/passwd") == "etc-passwd"
    assert slug("!!!") == "plan"
    assert slug("") == "plan"
    long = slug("word " * 100)
    assert len(long) <= MOST_SLUG and not long.endswith("-")


def test_free_name_counts_up(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "2026-11-28-garage.md").write_text("x")
    (b / "2026-11-28-garage-2.md").write_text("x")
    assert free_name([str(a), str(b)], date(2026, 11, 28), "Garage") == "2026-11-28-garage-3.md"


def test_render_shape():
    text = render(
        "Garage shelving",
        "## Goal\nShelves.\n",
        date(2026, 11, 28),
        datetime(2026, 11, 28, 14, 5),
        datetime(2026, 11, 28, 14, 31),
    )
    assert text.startswith(
        "---\nupdated: 2026-11-28\nstatus: plan\nfrom: Nova conversation, 14:05-14:31\n---\n# Garage shelving\n\n## Goal"
    )
    assert text.endswith("Shelves.\n")


def test_render_title_stays_one_line():
    text = render("Garage\n---\nstatus: x", "Body", date(2026, 11, 28), datetime(2026, 11, 28, 9), datetime(2026, 11, 28, 10))
    assert text == (
        "---\nupdated: 2026-11-28\nstatus: plan\nfrom: Nova conversation, 09:00-10:00\n---\n"
        "# Garage --- status: x\n\nBody\n"
    )


def test_list_plans_titles_and_dates(tmp_path):
    (tmp_path / "2026-11-24-revision.md").write_text("# Revision timetable\n")
    (tmp_path / "mine.md").write_text("no heading")
    # Mid-day, so any time zone gives the same date.
    os.utime(tmp_path / "mine.md", (1_699_963_200, 1_699_963_200))
    (tmp_path / "x.md").write_text("---\nupdated: 2026-11-28\n---\n# Garage\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.md").write_text("# Deep")
    plans = list_plans([str(tmp_path)])
    names = [(p.name, p.title) for p in plans]
    assert {p.name: p.day for p in plans}["mine.md"] == date(2023, 11, 14)
    assert names[0] == ("x.md", "Garage")
    assert ("2026-11-24-revision.md", "Revision timetable") in names
    assert ("mine.md", "mine") in names
    assert all(n != "deep.md" for n, _ in names)


def test_list_plans_day_sources_and_duplicates(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "2026-11-24-revision.md").write_text("# First\n")
    (b / "2026-11-24-revision.md").write_text("# Second\n")
    plans = list_plans([str(a), str(b)])
    assert [(p.title, p.day) for p in plans] == [("First", date(2026, 11, 24))]


def test_read_plan_refuses_anything_not_listed(tmp_path):
    (tmp_path / "a.md").write_text("# A")
    (tmp_path.parent / "secret.md").write_text("no")
    assert read_plan([str(tmp_path)], "a.md") == "# A"
    for bad in ("../secret.md", "/etc/passwd", "a", "", "sub/a.md"):
        assert read_plan([str(tmp_path)], bad) is None


def test_a_link_out_of_the_folder_is_neither_listed_nor_read(tmp_path):
    folder, outside = tmp_path / "plans", tmp_path / "outside"
    folder.mkdir()
    outside.mkdir()
    (outside / "secret.md").write_text("# Secret\n")
    (folder / "2026-11-20-real.md").write_text("# Real\n")
    os.symlink(outside / "secret.md", folder / "2026-11-21-link.md")
    os.symlink(outside, folder / "sub")
    os.symlink(folder / "2026-11-20-real.md", folder / "2026-11-22-inside.md")
    assert [e.name for e in list_plans([str(folder)])] == ["2026-11-20-real.md"]
    assert read_plan([str(folder)], "2026-11-21-link.md") is None
    assert read_plan([str(folder)], "2026-11-22-inside.md") is None
    assert read_plan([str(folder)], "2026-11-20-real.md") == "# Real\n"
