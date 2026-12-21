"""Render an eval result and its exhibits as a Word document."""

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from PIL import Image


def write_report(directory, run, *, filename="evidence.docx", project="OKE"):
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = section.left_margin = section.right_margin = Inches(1)
    for name, size in (("Normal", 12), ("Title", 18), ("Heading 1", 15), ("Heading 2", 13), ("Caption", 10)):
        style = document.styles[name]
        style.font.name, style.font.size = "Times New Roman", Pt(size)
        fonts = style.element.get_or_add_rPr().rFonts
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{attribute}"), None)
        style.font.color.rgb = RGBColor.from_string("000000")
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.line_spacing = 1.1
    for border in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")

    document.add_heading(f"{project} acceptance evidence", 0)
    document.add_paragraph(run["description"])
    for label, value in (
        ("Result", run["status"]), ("Case", run["case"]), ("Pulumi stack", run["stack"]),
        ("OCI region", run["region"]), ("Started UTC", run["started"]),
    ):
        paragraph = document.add_paragraph()
        paragraph.add_run(f"{label}  ").bold = True
        paragraph.add_run(str(value))
    if deployment := run.get("deployment_input"):
        document.add_paragraph(f"Archived Pulumi input  {deployment['filename']}")
        document.add_paragraph(f"SHA-256  {deployment['sha256']}", style="Caption")
    document.add_heading("Checks", 1)
    screenshots = {exhibit["file"]: exhibit for entry in run["checks"] for exhibit in entry.get("screenshots", [])}
    screenshot_numbers = {name: number for number, name in enumerate(screenshots, start=1)}
    manual_files = sorted({name for entry in run["checks"] for name in entry.get("evidence", []) if name.startswith("manual-")})
    command_files = [command["file"] for command in run["commands"]] + manual_files
    command_numbers = {name: number for number, name in enumerate(command_files, start=len(screenshots) + 1)}
    add_checks_table(document, run["checks"], screenshot_numbers, command_numbers)

    if screenshots:
        document.add_heading("Screenshot references", 1)
        for name, exhibit in screenshots.items():
            number = screenshot_numbers[name]
            heading = document.add_heading(f"Screenshot {number}", 2)
            add_bookmark(heading, number)
            path = directory / name
            with Image.open(path) as picture:
                width, height = picture.size
            caption = document.add_paragraph(exhibit["caption"], style="Caption")
            caption.paragraph_format.keep_with_next = True
            document.add_picture(str(path), width=Inches(min(6.5, 5.5 * width / height)))

    document.add_heading("Command evidence", 1)
    for command in run["commands"]:
        heading = document.add_heading(command["id"], 2)
        add_bookmark(heading, command_numbers[command["file"]])
        document.add_paragraph(command["command"])
        document.add_paragraph(f"Exit status {command['code']}. Full output in {command['file']}.", style="Caption")
        add_excerpt(document, directory / command["file"], tail=command.get("excerpt") == "tail")
    for name in manual_files:
        heading = document.add_heading(name, 2)
        add_bookmark(heading, command_numbers[name])
        add_excerpt(document, directory / name)
    if deployment:
        embed_deployment_input(document, directory / deployment["filename"], project=project)
    report = directory / filename
    document.save(report)
    return report


def embed_deployment_input(document, path, *, project="OKE"):
    """Add the archived Pulumi input as copyable text, with a link from the summary."""
    contents = path.read_text(encoding="utf-8")
    label = next(paragraph for paragraph in document.paragraphs
                 if paragraph.text == f"Archived Pulumi input  {path.name}")
    label.add_run("  ")
    add_reference(label, "View input", 0)

    heading = document.add_heading(f"{project} deployment input", 1)
    heading.paragraph_format.page_break_before = True
    add_bookmark(heading, 0)
    document.add_paragraph(path.name, style="Caption").paragraph_format.keep_with_next = True
    block = document.add_paragraph()
    block.paragraph_format.line_spacing = Pt(9.5)
    block.paragraph_format.widow_control = False
    value = block.add_run(contents)
    value.font.name = "Courier New"
    value.font.size = Pt(9)


def add_checks_table(document, checks, screenshot_numbers, command_numbers):
    table = document.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    table.autofit = False
    widths = [1.30, 0.95, 2.95, 1.30]
    for column, width in zip(table.columns, widths):
        column.width = Inches(width)
    header = table.rows[0]
    header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cell, label in zip(header.cells, ("Check", "Result", "Description", "References")):
        label_run = cell.paragraphs[0].add_run(label)
        label_run.bold = True
        label_run.font.size = Pt(10)
        fill = OxmlElement("w:shd")
        fill.set(qn("w:fill"), "EAF0F5")
        cell._tc.get_or_add_tcPr().append(fill)

    for entry in checks:
        row = table.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        check, result, description, references = row.cells
        for cell, value in ((check, entry["id"]), (result, entry["status"]), (description, entry["expected"])):
            cell.paragraphs[0].add_run(value)
        description.add_paragraph(entry["observed"])
        evidence = dict.fromkeys([*entry.get("evidence", []), *(x["file"] for x in entry.get("screenshots", []))])
        for index, name in enumerate(evidence):
            paragraph = references.add_paragraph() if index else references.paragraphs[0]
            if name in screenshot_numbers:
                number = screenshot_numbers[name]
                add_reference(paragraph, f"Screenshot {number}", number)
            elif name in command_numbers:
                add_reference(paragraph, name, command_numbers[name])
            else:
                paragraph.add_run(name)
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(4)
                paragraph.paragraph_format.line_spacing = 1.0
                for run in paragraph.runs:
                    run.font.size = Pt(10)


def add_bookmark(paragraph, number):
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(number))
    start.set(qn("w:name"), f"Evidence{number}")
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(number))
    paragraph._p.append(start)
    paragraph._p.append(end)


def add_reference(paragraph, label, number):
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), f"Evidence{number}")
    run = paragraph.add_run(label)
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor.from_string("175381")
    run.underline = True
    link.append(run._r)
    paragraph._p.append(link)


def add_excerpt(document, path, *, tail=False):
    lines = path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    if lines:
        excerpt = "\n".join(line[:220] for line in (lines[-14:] if tail else lines[:14]))
        if len(lines) > 14 or any(len(line) > 220 for line in lines):
            excerpt += "\n[See the evidence file for the full output.]"
        document.add_paragraph(excerpt).runs[0].font.size = Pt(10)
