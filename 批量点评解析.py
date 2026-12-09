"""CSV parsing only: no credential lookup, model calls, or persistent writes."""
import base64
import binascii
import csv
import io

HEADERS = ['学员编号', '作品编号', '点评正文', '点评来源', '原点评时间', '核对人']


def parse_enterprise_csv(encoded):
    if not isinstance(encoded, str) or len(encoded) > 1400000:
        raise ValueError('请选择1MB以内的CSV文件')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('文件编码无效') from None
    if not raw or len(raw) > 1024 * 1024:
        raise ValueError('文件为空或超过1MB')
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError('文件不是UTF-8或GB18030编码的CSV')
    if '\x00' in text:
        raise ValueError('不是可读取的CSV文本，请用模板另存为CSV')
    try:
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        actual = reader.fieldnames
        if not actual or len(actual) != len(HEADERS) or set(actual) != set(HEADERS):
            raise ValueError('表头必须与模板一致：' + '、'.join(HEADERS))
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError('CSV列数不一致，请检查引号和分隔符')
            if all(not value.strip() for value in row.values()):
                continue
            rows.append(row)
            if len(rows) > 200:
                raise ValueError('一次最多导入200条点评，请拆分文件')
        if not rows:
            raise ValueError('CSV中没有点评记录')
        return {'rows': rows, 'encoding': encoding, 'count': len(rows)}
    except csv.Error as error:
        raise ValueError('CSV格式错误：' + str(error)[:100]) from None
