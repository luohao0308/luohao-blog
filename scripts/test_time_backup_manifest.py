import gzip
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('backup_manifest', ROOT / 'deploy/time_backup_manifest.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def dump(extra=b'', version=20):
    return (b'CREATE TABLE `schema_migrations` (\n  `version` bigint NOT NULL,\n  `dirty` tinyint NOT NULL\n) ENGINE=InnoDB;\n'
            + f'INSERT INTO `schema_migrations` (`version`, `dirty`) VALUES ({version},0);\n'.encode()
            + b'CREATE TABLE `empty_table` (\n `id` int\n) ENGINE=InnoDB;\n'
            + b'CREATE TABLE `content` (\n `id` int,\n `body` text\n) ENGINE=InnoDB;\n'
            + extra + b'/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;\n')


MARKER = (b'CREATE TABLE `time_contract` (\n `id` int\n) ENGINE=InnoDB;\n'
          b'INSERT INTO `time_contract` (`id`) VALUES (1);\n')
MOMENTS = b'CREATE TABLE `moments` (\n `id` int\n) ENGINE=InnoDB;\n'


PROJECTS = (b'CREATE TABLE `projects` (\n  `kind` varchar(16),\n  `stage` varchar(16),\n'
            b'  `demo_url` varchar(512)\n) ENGINE=InnoDB;\n')


class ManifestTests(unittest.TestCase):
    def inspect(self, content):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'dump.gz'
            p.write_bytes(gzip.compress(content))
            return m.inspect_dump(p)

    def test_quotes_json_null_and_empty_tables(self):
        row = b'''INSERT INTO `content` (`id`, `body`) VALUES (1,'{"date":"2026-11-02T14:50:32Z","body":"a\\nb\\'c"}');\n'''
        result = self.inspect(dump(row))
        self.assertEqual(result['source_schema_version'], 20)
        self.assertEqual([x['rows'] for x in result['tables']], [1, 0, 1])
        self.inspect(dump(b'INSERT INTO `content` (`id`, `body`) VALUES (1,NULL);\n'))

    def test_moments_schema_requires_matching_table_and_utc_marker(self):
        snapshot = dump(MARKER + MOMENTS, version=22)
        actual = self.inspect(snapshot)
        self.assertEqual(actual['source_schema_version'], 22)
        self.assertEqual(next(t['rows'] for t in actual['tables'] if t['name'] == 'moments'), 0)
        populated = self.inspect(dump(MARKER + MOMENTS + b'INSERT INTO `moments` (`id`) VALUES (1);\n', version=22))
        with self.assertRaises(ValueError):
            m.compare(actual, populated)
        for invalid in [dump(MARKER, version=22), dump(MOMENTS, version=22),
                        dump(MARKER + MOMENTS, version=21), dump(MOMENTS, version=20),
                        dump(MARKER + MOMENTS, version=23), snapshot.replace(b'(22,0)', b'(22,1)')]:
            with self.subTest(data=invalid), self.assertRaises(ValueError):
                self.inspect(invalid)

    def test_showcase_requires_all_three_project_columns_in_version_23_only(self):
        snapshot = dump(MARKER + MOMENTS + PROJECTS, version=23)
        self.assertEqual(self.inspect(snapshot)['source_schema_version'], 23)
        for field in (b'`kind`', b'`stage`', b'`demo_url`'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.inspect(snapshot.replace(field, b'`old_field`'))
        for invalid in [dump(MARKER + PROJECTS, version=23), dump(MOMENTS + PROJECTS, version=23),
                        snapshot.replace(b'(23,0)', b'(22,0)'), snapshot.replace(b'(23,0)', b'(24,0)'),
                        snapshot.replace(b'(23,0)', b'(23,1)')]:
            with self.subTest(data=invalid), self.assertRaises(ValueError):
                self.inspect(invalid)

    def test_truncation_dirty_and_extended_insert_refused(self):
        for data in [dump()[:-20], dump(version=22), dump(b'INSERT INTO `content` (`id`, `body`) VALUES (1,NULL),(2,NULL);\n'), dump(b'INSERT INTO `missing` (`id`) VALUES (1);\n')]:
            with self.subTest(data=data[-50:]), self.assertRaises(ValueError):
                self.inspect(data)

    def test_redundant_charset_is_canonical_but_real_changes_are_not(self):
        before = [b'CREATE TABLE `test` (\n', b'  `body` varchar(32) COLLATE utf8mb4_bin NOT NULL,\n', b') ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;\n']
        after = [before[0], b'  `body` varchar(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,\n', before[2]]
        self.assertEqual(m.canonical_ddl(before), m.canonical_ddl(after))
        wrong_collation = [before[0], after[1].replace(b'utf8mb4_bin', b'utf8mb4_general_ci'), before[2]]
        wrong_charset = [before[0], after[1].replace(b'CHARACTER SET utf8mb4', b'CHARACTER SET latin1'), before[2]]
        self.assertNotEqual(m.canonical_ddl(before), m.canonical_ddl(wrong_collation))
        self.assertNotEqual(m.canonical_ddl(before), m.canonical_ddl(wrong_charset))

    def test_literal_text_is_not_normalized_and_comparison_rejects_changes(self):
        literal = b"  `body` varchar(32) DEFAULT 'COLLATE utf8mb4_bin CHARACTER SET utf8mb4' COMMENT 'COLLATE utf8mb4_bin'\n"
        tail = b') ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;\n'
        lines = [b'CREATE TABLE `test` (\n', literal, tail]
        self.assertEqual(m.canonical_ddl(lines), b''.join(lines))
        actual = literal.replace(b'varchar(32) DEFAULT', b'varchar(32) COLLATE utf8mb4_bin DEFAULT')
        expected = actual.replace(b'varchar(32) COLLATE', b'varchar(32) CHARACTER SET utf8mb4 COLLATE', 1)
        self.assertEqual(m.canonical_ddl([lines[0], actual, tail]), lines[0] + expected + tail)
        base = dump().replace(b' `body` text', b'  `body` varchar(32) COLLATE utf8mb4_bin DEFAULT NULL').replace(b'ENGINE=InnoDB;', b'ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;')
        normalized = base.replace(b'varchar(32) COLLATE', b'varchar(32) CHARACTER SET utf8mb4 COLLATE')
        m.compare(self.inspect(base), self.inspect(normalized))
        for changed in [base.replace(b'varchar(32) COLLATE utf8mb4_bin', b'varchar(32) COLLATE utf8mb4_general_ci'), base.replace(b'varchar(32) COLLATE utf8mb4_bin', b'varchar(32) CHARACTER SET latin1 COLLATE latin1_bin')]:
            with self.assertRaises(ValueError):
                m.compare(self.inspect(base), self.inspect(changed))

    def test_compare_rejects_extra_marker_and_changed_rows(self):
        old = self.inspect(dump())
        with self.assertRaises(ValueError):
            self.inspect(dump(b'CREATE TABLE `time_contract` (\n `id` int\n) ENGINE=InnoDB;\n'))
        extra = self.inspect(dump(MARKER, version=21))
        with self.assertRaises(ValueError):
            m.compare(old, extra)
        changed = self.inspect(dump(b'INSERT INTO `content` (`id`, `body`) VALUES (1,NULL);\n'))
        with self.assertRaises(ValueError):
            m.compare(old, changed)
        m.compare(old, old)


if __name__ == '__main__':
    unittest.main()
