"""Negative controls for the P10 cross-language lint. No project script is executed."""

from pathlib import Path
import tempfile
import unittest

from readability_lint import audit, scan


def counts(name, source):
    if isinstance(source, str):
        prefix = "#" if name.endswith(".py") else "//"
        synopsis = "\n".join(prefix + " " + label for label in ("模块职责", "上游入口", "线程模型", "修改指南"))
        source = (synopsis + "\n" + source).encode("utf-8")
    return scan({name: source})["total"]


def ps_bytes(code):
    header = "# 模块职责\n# 上游入口\n# 线程模型\n# 修改指南\n"
    code = header + code
    return b"\xef\xbb\xbf" + code.replace("\n", "\r\n").encode("utf-8")


class ReadabilityGate(unittest.TestCase):
    def test_headers_and_literals_are_not_business_statements(self):
        program = """
        class Loop {
          void visit() {
            String text = "ab;cd;var12";
            for (int i = 0; i < 3; i++) {
              sink(text);
              // ? a : b ? c : d
            }
          }
        }"""
        self.assertEqual(sum(counts("Loop.java", program).values()), 0)
        self.assertEqual(sum(counts("app.py", "print('x;y;z') # var2\n").values()), 0)

    def test_multiline_and_parenthesized_java_conditionals(self):
        program = """
        class Decision {
          int select(boolean cond, boolean flag) {
            return (cond ? flag : false)
                ? 1
                : flag ? 2 : 3;
          }
        }"""
        self.assertEqual(counts("Decision.java", program)["nested_ternaries"], 2)

    def test_spaced_and_nested_js(self):
        program = "function f(x, y) {\n  return x>0 ? 1 : y ? 2 : 3;\n}"
        metrics = counts("math.js", program)
        self.assertGreater(metrics["token_spacing"], 0)
        self.assertEqual(metrics["nested_ternaries"], 1)

    def test_python_grammar(self):
        source = """if flag:
    x = 2
else: x = 4
def f(): return 1
print(4); print(5)
g = 1 if live else (2 if warm else 3)
items = [[u for u in v] for v in data]
more = [u for v in data for u in v]
"""
        metrics = counts("test.py", source)
        self.assertEqual(metrics["packed_lines"], 3)
        self.assertEqual(metrics["nested_ternaries"], 1)
        self.assertEqual(metrics["nested_lists"], 2)
        self.assertEqual(counts("test.py", "def f(: pass\n")["syntax"], 1)

    def test_separate_packed_body_and_identifier_metrics(self):
        program = "class C {\n  void Run(Session s) {\n    int var58 = 2; Print(var58);\n"
        program += "    if (enabled) Run(s);\n  }\n}\n"
        metrics = counts("C.cs", program)
        self.assertEqual(metrics["business_initials"], 1)
        self.assertEqual(metrics["control_bodies"], 1)
        self.assertEqual(metrics["packed_lines"], 1)
        self.assertEqual(metrics["decompiler_names"], 2)

    def test_powershell_scopes_and_platform_bytes(self):
        scripts = {
            "ok.ps1": ps_bytes("for ($i = 0; $i -lt 4; $i++) {\n    Write-Host ';'\n}\n"),
            "modern.ps1": ps_bytes("$message = $null ?? 'alternate'\n"),
            "packed.ps1": ps_bytes("Write-Host 1; Write-Host 2\n"),
            "nobom.ps1": b"Write-Host 3\r\n",
            "bad.cmd": "@echo 不可\n".encode("utf-8"),
        }
        rows = scan(scripts)["by_path"]
        self.assertEqual(sum(rows["ok.ps1"]["counts"].values()), 0)
        self.assertGreater(rows["modern.ps1"]["counts"]["powershell_grammar"], 0)
        self.assertEqual(rows["packed.ps1"]["counts"]["packed_lines"], 1)
        self.assertEqual(rows["nobom.ps1"]["counts"]["platform_bytes"], 1)
        self.assertGreater(rows["bad.cmd"]["counts"]["platform_bytes"], 0)

    def test_depth_length_and_width_fail_the_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            before = root / "before"
            after = root / "after"
            before.mkdir()
            after.mkdir()
            (before / "must_stay.py").write_text("pass\n", encoding="utf-8")
            program = "def run():\n" + "    run()\n" * 61
            program += "    label = '" + "x" * 120 + "'\n"
            program += "".join("    " * indent + "if True:\n" for indent in range(1, 6))
            program += "    " * 6 + "return label\n"
            (after / "example.py").write_text(program, encoding="utf-8")
            report = audit(after, "independent-fixture", before)
            self.assertEqual(report["missing_files"], ["must_stay.py"])
            self.assertEqual(report["exit"], 1)
            for name in ("excess_depth", "long_functions", "long_code_lines"):
                self.assertEqual(report["after"]["total"][name], 1, name)

    def test_phase18_cross_file_and_catch_rules(self):
        sources = {
            "Mark.java": b"interface Mark {}",
            "C.java": b"class C implements Mark { boolean f(boolean a, boolean b) {"
                      b"try {return (a ? b : a) || (b ? a : b);} catch(Exception e) {return false;} } }",
        }
        totals = scan(sources)["total"]
        for metric in ("single_impl_wrapper_interfaces", "empty_or_swallowing_catch", "multi_ternary_lines"):
            self.assertEqual(totals[metric], 1, metric)
        self.assertEqual(totals["missing_chinese_header"], 2)
        self.assertEqual(counts("f.py", "x=0\n"*451)["oversize_files"], 1)

    def test_cpp_do_while_requires_multiline_body(self):
        source = "void test() {\n    do { tick(); } while (ready);\n}\n"
        self.assertEqual(counts("example.cpp", source)["control_bodies"], 1)


if __name__ == "__main__":
    unittest.main()
