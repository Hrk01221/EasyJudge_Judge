import signal

from judge import sandbox as sb
from judge.checkers import float_compare, token_compare
from judge.runner import classify


# ---- isolate meta parsing (sample meta files in isolate's format)

def test_meta_ok_with_cgroups():
    r = sb.parse_isolate_meta("time:0.012\ntime-wall:0.034\ncg-mem:3412\nexitcode:0\n")
    assert (r.status, r.time_s, r.memory_kb) == (sb.OK, 0.012, 3412)


def test_meta_timeout():
    r = sb.parse_isolate_meta("time:1.004\ntime-wall:1.020\nstatus:TO\nmessage:Time limit exceeded\n", 1)
    assert r.status == sb.TO and r.message == "Time limit exceeded"


def test_meta_oom_beats_signal():
    r = sb.parse_isolate_meta("status:SG\nexitsig:9\ncg-oom-killed:1\ncg-mem:262144\n", 1)
    assert r.status == sb.OOM


def test_meta_output_limit_is_sigxfsz():
    r = sb.parse_isolate_meta(f"status:SG\nexitsig:{int(signal.SIGXFSZ)}\n", 1)
    assert r.status == sb.OLE


def test_meta_segfault_and_nonzero_exit():
    assert sb.parse_isolate_meta("status:SG\nexitsig:11\n", 1).status == sb.SG
    assert sb.parse_isolate_meta("status:RE\nexitcode:3\n", 1).exit_code == 3


def test_meta_falls_back_to_max_rss_without_cgroups():
    assert sb.parse_isolate_meta("time:0.1\nmax-rss:2048\n").memory_kb == 2048


def test_isolate_internal_error():
    assert sb.parse_isolate_meta("", isolate_returncode=2).status == sb.XX
    assert sb.parse_isolate_meta("status:XX\nmessage:box broke\n", 2).status == sb.XX


# ---- isolate command line

def test_isolate_args_with_cgroups():
    box = sb.IsolateSandbox(box_id=3, cgroups=True)
    args = box.build_run_args(["./main"], sb.Limits(1, 4, 262144), "/tmp/m",
                              stdin="input.txt", stdout="output.txt")
    assert args[:3] == ["isolate", "--box-id=3", "--cg"]
    assert "--cg-mem=262144" in args and "--time=1" in args and "--wall-time=4" in args
    assert args[-3:] == ["--run", "--", "./main"]


def test_isolate_args_without_cgroups_use_address_space_limit():
    box = sb.IsolateSandbox(cgroups=False)
    args = box.build_run_args(["./main"], sb.Limits(1, 4, 1000), "/tmp/m")
    assert "--cg" not in args and "--mem=2000" in args


# ---- verdict mapping

def test_classify():
    assert classify(sb.RunResult(sb.TO, memory_kb=999999), 1000) == "TLE"
    assert classify(sb.RunResult(sb.SG, memory_kb=2000), 1000) == "MLE"
    assert classify(sb.RunResult(sb.OOM), 1000) == "MLE"
    assert classify(sb.RunResult(sb.OLE), 1000) == "OLE"
    assert classify(sb.RunResult(sb.RE), 1000) == "RE"
    assert classify(sb.RunResult(sb.XX), 1000) == "IE"
    assert classify(sb.RunResult(sb.OK, memory_kb=10), 1000) is None


# ---- checkers

def test_token_compare():
    assert token_compare(b"1 2\r\n3\n\n", b"1\n2 3")[0]
    ok, msg = token_compare(b"1 2 4", b"1 2 3")
    assert not ok and "token 3" in msg
    assert not token_compare(b"1 2", b"1 2 3")[0]


def test_float_compare():
    assert float_compare(b"0.3333333", b"0.333333333")[0]
    assert float_compare(b"1000000.5", b"1000000.0")[0]  # relative error 5e-7
    assert not float_compare(b"0.34", b"0.333333")[0]
    assert not float_compare(b"nan", b"1.0")[0]
