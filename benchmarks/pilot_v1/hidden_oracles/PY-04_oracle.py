from app.md_table import parse_markdown_table, to_csv


def test_hidden_markdown_table():
    md = "| Name | Role |\n| --- | --- |\n| Alice | Dev |\n| Bob | QA |\n"
    rows = parse_markdown_table(md)
    assert rows == [{"Name": "Alice", "Role": "Dev"}, {"Name": "Bob", "Role": "QA"}]
    csv_text = to_csv(rows)
    assert "Name,Role" in csv_text and "Alice,Dev" in csv_text and "Bob,QA" in csv_text
