"""Processing-script generation (basicFT2/3.com) and SMILE phase handling."""
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pipedraw import bruker, procgen, script, volume  # noqa: E402

HSQC = os.path.join(ROOT, "testdata", "2D", "4.hsqc")

SMILE_COM = """#!/bin/csh
xyz2pipe -in fid/test%03d.fid -x -verb \\
| nmrPipe -fn FT \\
| nmrPipe -fn PS -p0 22.0 -p1 0.0 -di \\
| pipe2xyz -out tmp/test%05d.ft1 -z -ov

xyz2pipe -in tmp/test%05d.ft1 -x -verb \\
| nusPipe -fn SMILE -nDim 3 -maxIter 2048 -report 1 -sample nuslist \\
                    -xApod SP -xQ1 0.50 -xQ2 0.95 -xQ3 1 -xELB 0.0 -xGLB 0.0 \\
                    -xT 100 -xP0 90.0 -xP1 0.0 \\
                    -yT 200 -yP0 0.0 -yP1 0.0 \\
| pipe2xyz -out ft1/test%05d.ft1 -x -ov

xyz2pipe -in ft1/test%05d.ft1 -x -verb \\
| nmrPipe -fn FT \\
| nmrPipe -fn PS -p0 90.0 -p1 0.0 -di \\
| nmrPipe -fn TP \\
| nmrPipe -fn ZTP \\
| pipe2xyz -out ft2/test%05d.ft2 -x -ov

xyz2pipe -in ft2/test%05d.ft2 -z -verb \\
| nmrPipe -fn FT \\
| nmrPipe -fn PS -p0 0.0 -p1 0.0 -di \\
| pipe2xyz -out ft/test%03d.ft3 -z -ov
"""


def test_smile_phases_are_its_arguments():
    ps = {p.pipe_dim: p for p in script.parse_ps(SMILE_COM)}
    assert sorted(ps) == [1, 2, 3]
    assert (ps[2].p0, ps[2].smile_axis) == (22.0, None)
    assert (ps[1].p0, ps[1].smile_axis) == (90.0, "x")
    assert ps[3].smile_axis == "y"
    new = script.set_ps(script.set_ps(SMILE_COM, 1, -88.5, 2.0), 3, 15.0, 0.0)
    ps = {p.pipe_dim: p for p in script.parse_ps(new)}
    assert (ps[1].p0, ps[1].p1, ps[3].p0) == (-88.5, 2.0, 15.0)
    # Both copies of each indirect phase change, as basicFT3.com writes them:
    # the SMILE argument and the PS step after the reconstruction.
    lines = new.splitlines()
    assert "-xP0 -88.5 -xP1 2.0" in lines[ps[1].line]
    assert "-p0 -88.5 -p1 2.0" in lines[ps[1].post_line]
    assert "-yP0 15.0" in lines[ps[3].line] and "-p0 15.0" in lines[ps[3].post_line]
    assert ps[1].post_line < ps[3].post_line


def test_smile_reads_the_applied_phase():
    """A script whose SMILE argument and PS step disagree (as an earlier
    PipeDraw left them) reports the PS step, which phases the spectrum."""
    text = SMILE_COM.replace("-xP0 90.0", "-xP0 45.0")
    ps = {p.pipe_dim: p for p in script.parse_ps(text)}
    assert ps[1].p0 == 90.0         # from the PS step after reconstruction
    fixed = script.set_ps(text, 1, 30.0, 0.0)
    assert "-xP0 30.0" in fixed and fixed.count("-p0 30.0") == 1


def test_arguments_from_settings():
    s = procgen.Settings(ndim=2, fid="test.fid", out="test.ft2",
                         dims={"x": procgen.DimSettings(q3="2", p0=22.0),
                               "y": procgen.DimSettings(ft="alt", p0=188.6, lp=True)},
                         solvent=True, ext_x1="11ppm", ext_xn="5.5ppm", baseline=True)
    a = procgen.arguments(s)
    pairs = dict(zip(a[::2], a[1::2]))
    assert pairs["-xP0"] == "22.0" and pairs["-yP0"] == "188.6" and pairs["-yFTARG"] == "alt"
    assert pairs["-yLP"] == "fb,ord=8" and pairs["-xSOL"] == "SOL"
    assert pairs["-xEXTX1"] == "11ppm" and pairs["-xBASEARG"] == "POLY,auto"
    cmd = procgen.command(s, "/tmp/x y/nmr.com")
    assert cmd.startswith("basicFT2.com ") and "'/tmp/x y/nmr.com'" in cmd


@pytest.mark.skipif(not (os.path.isdir(HSQC) and bruker.have_nmrpipe()),
                    reason="needs testdata/2D/4.hsqc and NMRPipe")
def test_hsqc_generate_and_process(tmp_path):
    work = tmp_path / "hsqc"
    work.mkdir()
    for n in ("acqus", "acqu2s", "ser", "pulseprogram"):
        shutil.copy(os.path.join(HSQC, n), work)
    shutil.copy(os.path.join(HSQC, "nmrproc.com"), work)       # its phases are reused
    (work / "fid.com").write_text(bruker.auto_fid_com(str(work))[0])
    subprocess.run(["csh", "fid.com"], cwd=work, check=True, capture_output=True)

    s = procgen.defaults(str(work / "test.fid"), bruker.load_experiment(str(work)))
    # The phases come from the folder's own nmrproc.com, whatever they are now.
    own = (work / "nmrproc.com").read_text()
    expected = (script.ps_for_dim(own, 2).p0, script.ps_for_dim(own, 1).p0)
    assert (s.dims["x"].p0, s.dims["y"].p0) == expected
    assert s.solvent and s.ext_x1 == "3%"        # basicFT's amide defaults (label HN)
    gen = tmp_path / "gen.com"
    subprocess.run(["csh", "-c", procgen.command(s, str(gen))], cwd=work, check=True,
                   capture_output=True)
    text = gen.read_text()
    assert [(p.pipe_dim, p.p0) for p in script.parse_ps(text)] == [(2, expected[0]),
                                                                   (1, expected[1])]
    (work / "nmrproc.com").write_text(text)
    subprocess.run(["csh", "nmrproc.com"], cwd=work, check=True, capture_output=True)
    spec = volume.load(str(work / "test.ft2"))
    assert spec.x.is_freq and spec.y.is_freq and spec.x.label == "HN"
    # With the phases from the hand-made script, peaks come out positive.
    strongest = spec.real.flat[np.argmax(np.abs(spec.real))]
    assert strongest > 0


HNCA = os.path.join(ROOT, "testdata", "3D", "HNCA")


@pytest.mark.skipif(not os.path.isdir(os.path.join(HNCA, "fid")),
                    reason="needs the converted testdata/3D/HNCA")
@pytest.mark.parametrize("mode", ["Complex", "States-TPPI"])
def test_states_tppi_gets_ft_alt_whatever_fid_com_calls_it(tmp_path, mode):
    """Accepting the check's fix (States-TPPI in fid.com) must not lose FT -alt:
    without it the 13C dimension comes out displaced by half its sweep width."""
    for n in ("acqus", "acqu2s", "acqu3s", "pulseprogram", "nuslist"):
        shutil.copy(os.path.join(HNCA, n), tmp_path)
    text = bruker.set_option(bruker.auto_fid_com(HNCA)[0], "zMODE", mode)
    (tmp_path / "fid.com").write_text(text)
    (tmp_path / "ser").touch()
    exp = bruker.load_experiment(str(tmp_path))
    s = procgen.defaults(os.path.join(HNCA, "fid", "test%03d.fid"), exp)
    assert s.dims["z"].ft == "alt"       # 13C, FnMODE 5
    assert s.dims["y"].ft == "None"      # 15N, Echo-AntiEcho


@pytest.mark.skipif(not (os.path.isdir(HNCA) and bruker.have_nmrpipe()
                         and os.environ.get("PIPEDRAW_SLOW")),
                    reason="needs testdata/3D/HNCA, NMRPipe and PIPEDRAW_SLOW=1 (~1.5 min)")
def test_hnca_smile_indirect_phasing(tmp_path):
    """Phasing 15N/13C through set_ps and reprocessing gives the same spectrum as
    basicFT3.com with those phases, and differs from the unphased one."""
    work = tmp_path / "HNCA"
    work.mkdir()
    for n in ("acqus", "acqu2s", "acqu3s", "ser", "pulseprogram", "nuslist"):
        shutil.copy(os.path.join(HNCA, n), work)
    text = bruker.set_option(bruker.auto_fid_com(str(work))[0], "zMODE", "States-TPPI")
    (work / "fid.com").write_text(text)
    subprocess.run(["csh", "fid.com"], cwd=work, check=True, capture_output=True)

    def run(script_text, out):
        (work / "nmrproc.com").write_text(script_text.replace("ft/test%03d.ft3", out))
        subprocess.run(["csh", "nmrproc.com"], cwd=work, check=True, capture_output=True)
        return volume.load(str(work / out)).cube()

    s = procgen.defaults(str(work / "fid" / "test%03d.fid"))
    gen = tmp_path / "gen.com"
    subprocess.run(["csh", "-c", procgen.command(s, str(gen))], cwd=work, check=True,
                   capture_output=True)
    base_text = gen.read_text()
    unphased = run(base_text, "a/test%03d.ft3")
    phased_text = script.set_ps(script.set_ps(base_text, 1, 90.0, 0.0), 3, 45.0, 0.0)
    ours = run(phased_text, "b/test%03d.ft3")

    s.dims["y"].p0, s.dims["z"].p0 = 90.0, 45.0
    subprocess.run(["csh", "-c", procgen.command(s, str(gen))], cwd=work, check=True,
                   capture_output=True)
    reference = run(gen.read_text(), "c/test%03d.ft3")

    corr = lambda a, b: np.corrcoef(a.ravel(), b.ravel())[0, 1]
    assert corr(ours, reference) > 0.9999
    assert corr(ours, unphased) < 0.9


def test_homonuclear_dims_match_in_order(tmp_path):
    """Two 1H dimensions (NOESY, TRACT) pair x with Bruker's direct dimension,
    not with whichever carrier happens to be a few Hz closer."""
    (tmp_path / "acqus").write_text("##$TD= 2048\n##$NUC1= <1H>\n##$SFO1= 600.05281843\n"
                                    "##$SW_h= 9615.38\n")
    (tmp_path / "acqu2s").write_text("##$TD= 12\n##$NUC1= <1H>\n##$SFO1= 600.05281963\n"
                                     "##$SW_h= 6009.62\n##$FnMODE= 1\n")
    (tmp_path / "ser").touch()
    exp = bruker.load_experiment(str(tmp_path))
    fs = bruker.parse_fid_com("bruk2pipe -in ./ser \\\n -xN 2048 -yN 12 \\\n"
                              " -xSW 9615.385 -ySW 6009.615 \\\n -xOBS 600.053 -yOBS 600.053 \\\n"
                              " -xMODE DQD -yMODE Real -ndim 2 \\\n -out ./test.fid -ov\n")
    m = bruker.match_dims(exp, fs)
    assert m["x"] is exp.dims[0] and m["y"] is exp.dims[1]
    assert bruker.checks(exp, fs) == []


@pytest.mark.skipif(not bruker.have_nmrpipe(), reason="needs NMRPipe")
def test_pseudo_2d_transforms_only_the_direct_dimension(tmp_path):
    """A TRACT-like pseudo-2D: 1D spectra for a list of delays. The delay axis
    must not be Fourier transformed."""
    work = tmp_path / "tract"
    work.mkdir()
    shutil.copy(os.path.join(HSQC, "acqus"), work)
    acqus = bruker.read_jcamp(os.path.join(HSQC, "acqus"))
    (work / "acqu2s").write_text(f"##$TD= 4\n##$NUC1= <1H>\n##$FnMODE= 1\n"
                                 f"##$SFO1= {acqus['SFO1']}\n##$SW_h= 1000\n")
    (work / "pulseprogram").write_text("define list<delay> vd=<$VDLIST>\n"
                                       + open(os.path.join(HSQC, "pulseprogram")).read())
    (work / "vdlist").write_text("1m\n10m\n40m\n120m\n")
    with open(os.path.join(HSQC, "ser"), "rb") as fh:
        (work / "ser").write_bytes(fh.read(4 * 2048 * 4))
    (work / "fid.com").write_text(bruker.auto_fid_com(str(work))[0])
    subprocess.run(["csh", "fid.com"], cwd=work, check=True, capture_output=True)

    exp = bruker.load_experiment(str(work))
    s = procgen.defaults(str(work / "test.fid"), exp)
    assert s.pseudo and s.rows == ["1 ms", "10 ms", "40 ms", "120 ms"]
    assert list(s.dims) == ["x"] and s.out == "test.ft1"
    cmd = procgen.command(s, "nmrproc.com")
    assert cmd.startswith("basicFT1.com")
    subprocess.run(["csh", "-c", cmd], cwd=work, check=True, capture_output=True)
    text = (work / "nmrproc.com").read_text()
    assert "TP" not in text.split() and text.count("-fn FT") == 1
    subprocess.run(["csh", "nmrproc.com"], cwd=work, check=True, capture_output=True)
    spec = volume.load(str(work / "test.ft1"))
    assert spec.x.is_freq and not spec.y.is_freq and spec.y.size == 4
    # Each row also as a 1D spectrum, named by its delay.
    from pipedraw import pseudo
    import nmrglue as ng
    paths = pseudo.write_rows(str(work / "test.ft1"))
    assert [os.path.basename(p) for p in paths] == ["01_1ms.ft1", "02_10ms.ft1",
                                                    "03_40ms.ft1", "04_120ms.ft1"]
    dic, row = ng.pipe.read(paths[2])
    assert row.ndim == 1 and dic["FDDIMCOUNT"] == 1 and np.allclose(row, spec.real[2])
    assert pseudo.write_rows(str(work / "test.fid")) == []       # not transformed
