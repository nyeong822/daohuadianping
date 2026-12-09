import base64
import csv
import io
import unittest
from 批量点评解析 import parse_enterprise_csv, HEADERS


def fixture(rows, headers=HEADERS, encoding='utf-8-sig'):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerows(rows)
    return base64.b64encode(buffer.getvalue().encode(encoding)).decode()


class CsvTests(unittest.TestCase):
    def test_quoted_commas_newlines_and_unicode_preserved(self):
        text = '颜色过渡,有层次\n请保留“水纹”与"边缘"'
        parsed = parse_enterprise_csv(fixture([['s1', 'w1', text, '企业点评', '', '老师']]))
        self.assertEqual(parsed['rows'][0]['点评正文'], text)
        self.assertEqual(parsed['count'], 1)

    def test_gb18030_supported(self):
        result = parse_enterprise_csv(fixture([['s1', 'w1', '保留水纹', '企业', '', '老师']], encoding='gb18030'))
        self.assertEqual(result['encoding'], 'gb18030')

    def test_duplicate_or_missing_headers_rejected(self):
        for headers in [HEADERS[:-1], HEADERS[:-1] + ['点评正文']]:
            with self.assertRaises(ValueError):
                parse_enterprise_csv(fixture([], headers=headers))

    def test_extra_or_missing_cells_rejected(self):
        for row in [['s1'], ['x'] * 7]:
            with self.assertRaises(ValueError):
                parse_enterprise_csv(fixture([row]))

    def test_blank_file_rejected_and_blank_rows_skipped(self):
        with self.assertRaises(ValueError):
            parse_enterprise_csv(fixture([[''] * 6]))
        self.assertEqual(parse_enterprise_csv(fixture([[''] * 6, ['s', 'w', '点评', '企业', '', '老师']]))['count'], 1)

    def test_more_than_200_rows_rejected(self):
        with self.assertRaises(ValueError):
            parse_enterprise_csv(fixture([['s', 'w', '点评', '企业', '', '老师']] * 201))

    def test_invalid_base64_and_oversize_rejected(self):
        for content in ['bad!base64', '', 'a' * 1400001]:
            with self.assertRaises(ValueError):
                parse_enterprise_csv(content)

    def test_reordered_columns_use_named_fields(self):
        headers = list(reversed(HEADERS))
        result = parse_enterprise_csv(fixture([['老师', '', '企业', '点评', 'w1', 's1']], headers=headers))
        self.assertEqual(result['rows'][0]['学员编号'], 's1')


if __name__ == '__main__':
    unittest.main()
