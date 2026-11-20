"""Minimal .xlsx writer (standard library only). Returns the file as bytes."""

import datetime as _dt
import io
import re
import zipfile
from xml.sax.saxutils import escape as _xml_escape

_ILLEGAL_XML = re.compile(u"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _x(s):
    return _xml_escape(_ILLEGAL_XML.sub("", str(s)), {'"': "&quot;"})


def col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _sheet_xml(rows, widths, header=True, freeze=True, autofilter=True):
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
    if freeze and header:
        out.append('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
                   'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>')
    out.append("<cols>")
    for i, w in enumerate(widths):
        out.append('<col min="%d" max="%d" width="%s" customWidth="1"/>' % (i + 1, i + 1, w))
    out.append("</cols><sheetData>")
    for r, row in enumerate(rows):
        out.append('<row r="%d">' % (r + 1))
        for c, val in enumerate(row):
            ref = "%s%d" % (col(c), r + 1)
            style = ' s="1"' if (header and r == 0) else ""
            if isinstance(val, _dt.datetime):   # naive local time -> Excel date with a date format
                serial = (val - _dt.datetime(1899, 12, 30)).total_seconds() / 86400.0
                out.append('<c r="%s" s="2"><v>%.8f</v></c>' % (ref, serial))
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                out.append('<c r="%s"%s><v>%s</v></c>' % (ref, style, val))
            else:
                out.append('<c r="%s"%s t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>'
                           % (ref, style, _x(val)))
        out.append("</row>")
    out.append("</sheetData>")
    if autofilter and header and len(rows) > 1:
        out.append('<autoFilter ref="A1:%s%d"/>' % (col(len(rows[0]) - 1), len(rows)))
    out.append("</worksheet>")
    return "".join(out)


def build_xlsx(sheets):
    """sheets: list of (name, rows, widths, opts). Returns the workbook as bytes."""
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>']
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    defined = []
    for i, (name, _rows, _w, _o) in enumerate(sheets, start=1):
        ct.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/'
                  'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' % i)
        wb.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (_x(name), i, i))
        rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/'
                    '2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (i, i))
        if _o.get("autofilter", True) and len(_rows) > 1:
            defined.append('<definedName name="_xlnm._FilterDatabase" localSheetId="%d" hidden="1">'
                           "'%s'!$A$1:$%s$%d</definedName>"
                           % (i - 1, _x(name).replace("'", "''"), col(len(_rows[0]) - 1), len(_rows)))
    ct.append("</Types>")
    wb.append("</sheets>")
    if defined:
        wb.append("<definedNames>" + "".join(defined) + "</definedNames>")
    wb.append("</workbook>")
    n = len(sheets)
    rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/'
                '2006/relationships/styles" Target="styles.xml"/>' % (n + 1))
    rels.append("</Relationships>")
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd hh:mm:ss"/></numFmts>'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
              '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill>'
              '<fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
              '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
              '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
              '</styleSheet>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                 'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "".join(ct))
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", "".join(wb))
        z.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
        z.writestr("xl/styles.xml", styles)
        for i, (_n, rows, widths, opts) in enumerate(sheets, start=1):
            z.writestr("xl/worksheets/sheet%d.xml" % i, _sheet_xml(rows, widths, **opts))
    return buf.getvalue()
