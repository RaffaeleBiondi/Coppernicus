"""The parts as heat capacities (coppernicus.engine.part_bodies): the box of a 3D model file, how a
model path is found, and the area of a part. Every board and model here is written by the test."""

import json
import math
import time
from pathlib import Path

import numpy as np
import pytest
from kipi.core.progress import Canceled

from coppernicus.engine import Board, step_points
from coppernicus.engine import part_bodies as reader
from coppernicus.engine.part_bodies import ModelError, ModelFinder, part_bodies, place, read_model_points

# ---------------------------------------------------------------------- files

BOX = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]        # a unit cube's corners


def write_wrl(path, size_mm, extra=""):
    """A box from the origin, ``size_mm``, in KiCad's VRML unit (0.1 inch)."""
    pts = ", ".join(" ".join(f"{c * s / 2.54:.9g}" for c, s in zip(p, size_mm)) for p in BOX)
    path.write_text("#VRML V2.0 utf8\n" + extra
                    + "Shape { geometry IndexedFaceSet { coord Coordinate { point [" + pts
                    + "] }\n texCoord TextureCoordinate { point [0 0, 900 900] } } }\n", encoding="utf-8")
    return path


UNITS = {"mm": ("SI_UNIT(.MILLI.,.METRE.)", 1.0), "m": ("SI_UNIT($,.METRE.)", 1000.0),
         "inch": ("SI_UNIT(.MILLI.,.METRE.)", 25.4)}


def step_file(path, body, unit="mm"):
    """A STEP file with these entities, and points that are not on the body: far away, and a
    surface's parameters (two coordinates)."""
    lines = ["ISO-10303-21;", "HEADER;", "ENDSEC;", "DATA;",
             f"#1 = ( LENGTH_UNIT() NAMED_UNIT(*) {UNITS[unit][0]} );"]
    if unit == "inch":
        lines.append("#2 = ( CONVERSION_BASED_UNIT('INCH',#3) LENGTH_UNIT() NAMED_UNIT(#4) );")
    lines += ["#8 = CARTESIAN_POINT('',(1.E+03,2.E+03,\n  3.E+03));",
              "#9 = CARTESIAN_POINT('',(1.E+05,2.E+05));",
              *body, "ENDSEC;", "END-ISO-10303-21;"]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def box_edges(first, size_mm, k=1.0):
    """The twelve edges of a box from the origin, entities from ``first`` (it takes 100 numbers)."""
    def xyz(p):
        return ",".join(f"{c * s / k:.9E}" for c, s in zip(p, size_mm))
    out = [f"#{first + n} = CARTESIAN_POINT('a ''name''; (x) #7',({xyz(p)}));" for n, p in enumerate(BOX)]
    out += [f"#{first + 10 + n} = VERTEX_POINT('',#{first + n});" for n in range(8)]
    out.append(f"#{first + 20} = LINE('',#8,#8);")
    pairs = [(i, j) for i in range(8) for j in range(i) if sum(a != b for a, b in zip(BOX[i], BOX[j])) == 1]
    return out + [f"#{first + 30 + n} = EDGE_CURVE('',#{first + 10 + i},#{first + 10 + j},#{first + 20},.T.);"
                  for n, (i, j) in enumerate(pairs)]


def write_step(path, size_mm, unit="mm", extra=()):
    return step_file(path, [*box_edges(100, size_mm, UNITS[unit][1]), *extra], unit)


def size(points):
    return tuple(np.ptp(points, axis=0))


def test_a_vrml_box_is_read_in_tenths_of_an_inch(tmp_path):
    points, note = read_model_points(write_wrl(tmp_path / "a.wrl", (3.0, 2.0, 1.5)))
    assert size(points) == pytest.approx((3.0, 2.0, 1.5)) and note == ""      # not the texture's points


@pytest.mark.parametrize("unit", list(UNITS))
@pytest.mark.parametrize("suffix", [".step", ".stp", ".STEP"])
def test_a_step_box_is_read_in_the_files_unit(tmp_path, unit, suffix):
    points, note = read_model_points(write_step(tmp_path / f"a{suffix}", (3.0, 2.0, 1.5), unit))
    assert size(points) == pytest.approx((3.0, 2.0, 1.5)) and note == ""      # not the 2-D parameters


def frame(n, origin, z=(0, 0, 1), x=(1, 0, 0)):
    """An AXIS2_PLACEMENT_3D #n (and its own #n+1 to #n+3)."""
    def t(v):
        return ",".join(f"{float(c)}" for c in v)
    return [f"#{n} = AXIS2_PLACEMENT_3D('',#{n + 1},#{n + 2},#{n + 3});",
            f"#{n + 1} = CARTESIAN_POINT('',({t(origin)}));",
            f"#{n + 2} = DIRECTION('',({t(z)}));", f"#{n + 3} = DIRECTION('',({t(x)}));"]


def arc_file(path, start, end, sense, curve):
    return step_file(path, [
        *frame(20, (5, 0, 0)), f"#30 = CARTESIAN_POINT('',({start}));", f"#31 = CARTESIAN_POINT('',({end}));",
        "#32 = VERTEX_POINT('',#30);", f"#33 = VERTEX_POINT('',#{30 if start == end else 31});",
        curve, "#35 = SURFACE_CURVE('',#34,(#36),.PCURVE_S1.);",
        f"#37 = EDGE_CURVE('',#32,#{32 if start == end else 33},#35,.{sense}.);"])


@pytest.mark.parametrize("start, end, sense, low, high", [
    ("7.,0.,0.", "7.,0.,0.", "T", (3, -2), (7, 2)),                  # a whole circle
    ("7.,0.,0.", "5.,2.,0.", "T", (5, 0), (7, 2)),                   # its first quarter
    ("7.,0.,0.", "5.,2.,0.", "F", (3, -2), (7, 2)),                  # the other three, clockwise
])
def test_a_round_edge_spans_its_arc_not_its_centre(tmp_path, start, end, sense, low, high):
    circle = "#34 = CIRCLE('',#20,2.);"
    points, note = read_model_points(arc_file(tmp_path / "a.step", start, end, sense, circle))
    assert points[:, :2].min(axis=0) == pytest.approx(low, abs=0.01) and note == ""
    assert points[:, :2].max(axis=0) == pytest.approx(high, abs=0.01) and np.ptp(points[:, 2]) == 0


def test_an_ellipse_and_a_spline_span_their_curves(tmp_path):
    points, _ = read_model_points(arc_file(tmp_path / "a.step", "8.,0.,0.", "8.,0.,0.", "T",
                                           "#34 = ELLIPSE('',#20,3.,1.);"))
    assert size(points) == pytest.approx((6, 2, 0), rel=0.01)
    # A quarter circle as a weighted spline, then a parabola: neither reaches its middle pole.
    poles = ["#40 = CARTESIAN_POINT('',(7.,0.,0.));", "#41 = CARTESIAN_POINT('',(7.,2.,0.));",
             "#42 = CARTESIAN_POINT('',(5.,2.,0.));", "#43 = CARTESIAN_POINT('',(5.,-2.,0.));"]
    weighted = ("#34 = ( BOUNDED_CURVE() B_SPLINE_CURVE(2,(#40,#41,#42),.UNSPECIFIED.,.F.,.F.) "
                "B_SPLINE_CURVE_WITH_KNOTS((3,3),(0.,1.),.UNSPECIFIED.) CURVE() "
                "GEOMETRIC_REPRESENTATION_ITEM() "
                "RATIONAL_B_SPLINE_CURVE((1.,0.707106781187,1.)) REPRESENTATION_ITEM('') );")
    points, _ = read_model_points(arc_file(tmp_path / "b.step", "7.,0.,0.", "5.,2.,0.", "T",
                                           "\n".join([weighted, *poles])))
    assert np.hypot(points[:, 0] - 5, points[:, 1]) == pytest.approx(np.full(len(points), 2.0), rel=1e-6)
    plain = ("#34 = B_SPLINE_CURVE_WITH_KNOTS('',2,(#40,#41,#43),.UNSPECIFIED.,.F.,.F.,(3,3),(0.,1.),"
             ".UNSPECIFIED.);")
    points, _ = read_model_points(arc_file(tmp_path / "c.step", "7.,0.,0.", "5.,-2.,0.", "T",
                                           "\n".join([plain, *poles])))
    assert points[:, 1].max() == pytest.approx(2 / 3, rel=1e-3)       # 4t(1-t) - 2t², at t = 1/3
    unread = plain.replace("(3,3)", "(3,2)")                          # knots that do not fit: the poles
    points, _ = read_model_points(arc_file(tmp_path / "d.step", "7.,0.,0.", "5.,-2.,0.", "T",
                                           "\n".join([unread, *poles])))
    assert points[:, 1].max() == 2


def assembly(swap=False, move="#40 = ITEM_DEFINED_TRANSFORMATION('','',#20,#24);"):
    """A 3 × 2 × 1 box placed once, turned a quarter about z and moved by (10, 0, 5); its
    representation is reached through a plain relationship, as writers do."""
    pair = "#52,#51" if swap else "#51,#52"
    edges = box_edges(100, (3, 2, 1))
    return [*edges, *frame(20, (0, 0, 0)), *frame(24, (10, 0, 5), x=(0, 1, 0)), move,
            "#50 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#60),#7);",
            f"#60 = MANIFOLD_SOLID_BREP('',({','.join(e.split(' ')[0] for e in edges[-12:])}));",
            "#51 = SHAPE_REPRESENTATION('',(#20),#7);", "#52 = SHAPE_REPRESENTATION('',(#24),#7);",
            "#53 = SHAPE_REPRESENTATION_RELATIONSHIP('','',#51,#50);",
            f"#54 = ( REPRESENTATION_RELATIONSHIP('','',{pair}) "
            "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#40) SHAPE_REPRESENTATION_RELATIONSHIP() );",
            "#55 = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#54,#7);"]


@pytest.mark.parametrize("swap", [False, True])
def test_the_parts_of_a_step_assembly_are_placed(tmp_path, swap):
    points, note = read_model_points(step_file(tmp_path / "a.step", assembly(swap)))
    assert points.min(axis=0) == pytest.approx((8, 0, 5)) and points.max(axis=0) == pytest.approx((10, 3, 6))
    assert note == ""


def product_assembly(named="part first", extra=()):
    """:func:`assembly` with the products it belongs to, as CAD programs write them: #70 the part (its shape
    #51), #73 the assembly (#52), #76 the part's use in it. ``named``: how the placement lists the two."""
    body = assembly()
    if named == "assembly first":                    # with its two frames in the same order
        body = [x.replace("(#40)", "(#41)").replace("'',#51,#52", "'',#52,#51") for x in body]
        body.append("#41 = ITEM_DEFINED_TRANSFORMATION('','',#24,#20);")
    elif named == "frames crossed":                  # the part first, the assembly's frame first
        body = [x.replace("'',#20,#24", "'',#24,#20") for x in body]
    body = [x.replace("REPRESENTATION(#54,#7)", "REPRESENTATION(#54,#77)") for x in body]
    return [*body, "#70 = PRODUCT_DEFINITION('design','',#7,#7);",
            "#71 = PRODUCT_DEFINITION_SHAPE('','',#70);",
            "#72 = SHAPE_DEFINITION_REPRESENTATION(#71,#51);",
            "#73 = PRODUCT_DEFINITION('design','',#7,#7);", "#74 = PRODUCT_DEFINITION_SHAPE('','',#73);",
            "#75 = SHAPE_DEFINITION_REPRESENTATION(#74,#52);",
            "#76 = NEXT_ASSEMBLY_USAGE_OCCURRENCE('1','','',#73,#70,$);",
            "#77 = PRODUCT_DEFINITION_SHAPE('','',#76);", *extra]


@pytest.mark.parametrize("named", ["part first", "assembly first", "frames crossed"])
def test_the_products_say_which_is_the_part_and_which_the_assembly(tmp_path, named):
    points, note = read_model_points(step_file(tmp_path / "a.step", product_assembly(named)))
    assert points.min(axis=0) == pytest.approx((8, 0, 5)) and points.max(axis=0) == pytest.approx((10, 3, 6))
    assert note == ""


@pytest.mark.parametrize("owner", [
    ["#80 = SHAPE_ASPECT('','',#71,.F.);", "#81 = PROPERTY_DEFINITION('','',#80);"],
    ["#80 = SHAPE_ASPECT('','',#71,.F.);", "#81 = PRODUCT_DEFINITION_SHAPE('','',#80);"],
    ["#81 = PROPERTY_DEFINITION('','',#70);"]])
def test_a_second_representation_of_the_same_solid_is_not_a_second_body(tmp_path, owner):
    """One for an aspect of the shape or for the drawing's notes: nothing places it."""
    second = [*owner, "#82 = SHAPE_REPRESENTATION('',(#60),#7);",
              "#83 = SHAPE_DEFINITION_REPRESENTATION(#81,#82);"]
    points, note = read_model_points(step_file(tmp_path / "a.step", product_assembly(extra=second)))
    assert points.min(axis=0) == pytest.approx((8, 0, 5)) and points.max(axis=0) == pytest.approx((10, 3, 6))
    assert note == ""


def ball(n, centre, radius, face="ADVANCED_FACE"):
    """A whole sphere whose face has a vertex and no edge (it takes 10 numbers from ``n``)."""
    x, y, z = centre
    return [*frame(n, centre), f"#{n + 4} = SPHERICAL_SURFACE('',#{n},{radius:.4f});",
            f"#{n + 5} = CARTESIAN_POINT('',({x:.4f},{y:.4f},{z - radius:.4f}));",
            f"#{n + 6} = VERTEX_POINT('',#{n + 5});", f"#{n + 7} = VERTEX_LOOP('',#{n + 6});",
            f"#{n + 8} = FACE_BOUND('',#{n + 7},.T.);", f"#{n + 9} = {face}('',(#{n + 8}),#{n + 4},.T.);"]


@pytest.mark.parametrize("face", ["ADVANCED_FACE", "FACE_SURFACE"])
def test_a_ball_without_an_edge_counts(tmp_path, face):
    """The balls of a BGA: here 0.8 mm below a 6 × 6 × 1 mm body."""
    balls = [*ball(200, (3, 3, -0.3), 0.5, face), *ball(210, (1, 1, -0.3), 0.5, face)]
    body = [*box_edges(100, (6, 6, 1)), *balls]
    points, note = read_model_points(step_file(tmp_path / "a.step", body))
    assert size(points) == pytest.approx((6, 6, 1.8)) and note == ""
    assert size(place(points, rotate=(0, 90, 0))) == pytest.approx((1.8, 6, 6))
    placed = [x.replace("SOLID_BREP('',(", "SOLID_BREP('',(#209,") for x in product_assembly()]
    points, _ = read_model_points(step_file(tmp_path / "b.step", [*placed, *balls]))
    assert points[:, 2].min() == pytest.approx(5 - 0.8) and points[:, 2].max() == pytest.approx(6)


def test_a_ball_with_edges_is_read_from_them(tmp_path):
    """A face cut out of a sphere is not the whole sphere."""
    cut = [x.replace("VERTEX_LOOP('',#206)", "EDGE_LOOP('',(#130))") for x in ball(200, (3, 3, 0), 2.9)]
    points, _ = read_model_points(step_file(tmp_path / "a.step", [*box_edges(100, (6, 6, 1)), *cut]))
    assert size(points) == pytest.approx((6, 6, 1))


def test_a_very_long_reference_list_is_read_only_as_far_as_needed():
    unit = b"ISO-10303-21;#1=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));"
    f = step_points._File(unit + b"#2=A(#3,#4" + b",#5" * 1000 + b");", step_points.Budget())
    assert f.refs(2, 2) == [3, 4] and f.refs(2, 0) == [] and len(f.refs(2)) == 1002 and f.refs(9, 2) == []


def test_a_comment_inside_a_step_entity_is_no_data(tmp_path):
    """Its apostrophe opens no string, its ; ends nothing."""
    plain = read_model_points(step_file(tmp_path / "a.step", box_edges(100, (2, 3, 4))))
    body = [x.replace("EDGE_CURVE(", "/* don't; #1 */ EDGE_CURVE(") for x in box_edges(100, (2, 3, 4))]
    assert np.array_equal(read_model_points(step_file(tmp_path / "b.step", body))[0], plain[0])


def test_what_a_file_gives_only_in_part_is_named(tmp_path):
    odd = step_file(tmp_path / "a.step", assembly(move="#40 = CARTESIAN_TRANSFORMATION_OPERATOR_3D('',#20);"))
    points, note = read_model_points(odd)
    assert size(points) == pytest.approx((3, 2, 1)) and "assembly are not applied" in note
    wrl = write_wrl(tmp_path / "a.wrl", (1, 1, 1), extra="Transform { translation 1 0 0 children [ ] }\n")
    assert "Transform" in read_model_points(wrl)[1]
    bare = step_file(tmp_path / "b.step", ["#10 = CARTESIAN_POINT('',(0.,0.,0.));"])
    points, note = read_model_points(bare)
    assert size(points) == pytest.approx((1000, 2000, 3000)) and "construction points included" in note
    faces = step_file(tmp_path / "c.step", [*box_edges(100, (3, 2, 1))[:8],
                                               "#200 = POLY_LOOP('',(#100,#103,#107));"])
    assert size(read_model_points(faces)[0]) == pytest.approx((3, 2, 1))


def test_many_points_keep_their_box(tmp_path):
    """Only the hull's points are kept, so a turned model has the same box as all its points."""
    rng = np.random.default_rng(1)
    pts = rng.uniform(-1, 1, (3000, 3)) * (4, 2, 1)
    path = tmp_path / "many.wrl"
    path.write_text("Coordinate { point ["
                    + ",\n".join(" ".join(map(repr, map(float, p / 2.54))) for p in pts)
                    + "] }", encoding="utf-8")
    points, _ = read_model_points(path)
    assert len(points) < 1500
    assert size(place(points, rotate=(20, 30, 40))) == pytest.approx(size(place(pts, rotate=(20, 30, 40))))


@pytest.mark.parametrize("name, data, words", [
    ("a.wrl", b"#VRML V2.0 utf8\n", "no points"),
    ("a.wrl", b"Coordinate { point [1 2 3 4] }", "not triples"),
    ("a.wrl", b"Coordinate { point [1 2 x] }", "cannot be read"),
    ("a.wrl", b"\x1f\x8b\x00\x00", "no points"),
    ("a.step", b"garbage", "not a STEP file"),
    ("a.step", b"ISO-10303-21; #1=CARTESIAN_POINT('',(0.,0.,0.));", "length unit"),
    ("a.step", b"ISO-10303-21; SI_UNIT(.MILLI.,.METRE.); #1=EDGE_CURVE('',#2,#3,#4,.T.);", "cannot be read"),
    ("a.step", b"ISO-10303-21; SI_UNIT(.MILLI.,.METRE.);", "no points"),
    ("a.iges", b"", "not a format"),
])
def test_an_unreadable_file_says_why(tmp_path, name, data, words):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(ModelError, match=words):
        read_model_points(tmp_path / name)
    with pytest.raises(ModelError):
        read_model_points(tmp_path / f"missing_{name}")


# ---------------------------------------------------------------------- someone else's files

HEAD = ("ISO-10303-21;\n#900=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));\n"
        "#1=CARTESIAN_POINT('',(0.,0.,0.));#2=CARTESIAN_POINT('',(1.,1.,1.));"
        "#3=VERTEX_POINT('',#1);#4=VERTEX_POINT('',#2);#6=EDGE_CURVE('',#3,#4,#5,.T.);")
PLACED = ("#7=DIRECTION('',(0.,0.,1.));#8=DIRECTION('',(1.,0.,0.));#9=AXIS2_PLACEMENT_3D('',#1,#7,#8);"
          "#10=AXIS2_PLACEMENT_3D('',#2,#7,#8);#11=ITEM_DEFINED_TRANSFORMATION('','',#9,#10);"
          "#1000=SHAPE_REPRESENTATION('',(#6,#9),#900);")


def nested(levels, times):
    """An assembly of ``levels``, each placed ``times`` times in the next."""
    out = [HEAD, PLACED]
    for k in range(1, levels + 1):
        out.append(f"#{1000 + k}=SHAPE_REPRESENTATION('',(#10),#900);")
        out += [f"#{100000 + times * k + j}=(REPRESENTATION_RELATIONSHIP('','',#{999 + k},#{1000 + k})"
                "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#11)SHAPE_REPRESENTATION_RELATIONSHIP());"
                for j in range(times)]
    return "".join(out)


def spline(times, degree=3):
    return HEAD + (f"#5=B_SPLINE_CURVE_WITH_KNOTS('',{degree},(#1,#2,#1,#2),.UNSPECIFIED.,.F.,.F.,({times}),"
                   "(0.,1.),.UNSPECIFIED.);")


HOSTILE = {                                                  # name -> (text, or what makes a long one, words)
    "a curve of itself.step": (HEAD + "#5=SURFACE_CURVE('',#5,(),.PCURVE_S1.);", "refers to itself"),
    "a ring of curves.step": (HEAD + "#5=SEAM_CURVE('',#12);#12=TRIMMED_CURVE('',#5);", "refers to itself"),
    "doubled 20 times.step": (nested(20, 2), "places parts more than"),
    "1500 levels.step": (nested(1500, 1), "levels"),
    "no end of entity.step": (HEAD + "#5=CARTESIAN_POINT('',(0.,0.,0.))" * 20000, "does not end"),
    "no end of string.step": (HEAD + "#5=X('" * 100001, "does not end"),
    "many strings.step": (lambda: HEAD + "#5=X(" + "''" * 5_100_000 + ");", "strings"),
    "one long run of brackets.step": (HEAD.split("#1=")[0] + "#5=" + "(" * 1_000_000 + ";", "no points"),
    "a ball of no radius.step": (
        HEAD + "#5=SPHERICAL_SURFACE('',#1);#6=ADVANCED_FACE('',(),#5,.T.);", "STEP"),
    "a face of nothing.step": (
        HEAD + "#5=SPHERICAL_SURFACE('',#1,1.);#6=ADVANCED_FACE('',(),$,.T.);", "cannot be read"),
    "balls without end.step": (
        lambda: HEAD + "#4=AXIS2_PLACEMENT_3D('',#1,$,$);#5=SPHERICAL_SURFACE('',#4,1.);" + "".join(
            f"#{k}=ADVANCED_FACE('',(),#5,.T.);" for k in range(9, 50009)), "5,000,000 points"),
    "no end of list.wrl": ("Coordinate{point[" * 60000, "does not end"),
    "too many points.wrl": (lambda: "Coordinate{point[" + "0 " * 16_000_000 + "]}", "5,000,000 points"),
    "huge.wrl": ("Coordinate{point[1e308 1e308 1e308 -1e308 -1e308 -1e308]}", "not finite"),
}


@pytest.mark.parametrize("name", list(HOSTILE))
def test_a_damaged_or_hostile_file_is_no_model_and_soon(tmp_path, name):
    data, words = HOSTILE[name]
    (tmp_path / name).write_text(data() if callable(data) else data, encoding="utf-8")
    start = time.monotonic()
    with pytest.raises(ModelError, match=words):
        read_model_points(tmp_path / name)
    assert time.monotonic() - start < 10                     # most take milliseconds; it was for ever


@pytest.mark.parametrize("times, degree", [
    ("1000000000000,4", 3), ("1e999,4", 3), ("99999999999999999999,4", 3), ("-4,12", 3), ("4.5,3.5", 3),
    ("4,4", 99999)])
def test_a_spline_with_absurd_knots_gives_its_poles(tmp_path, times, degree):
    (tmp_path / "a.step").write_text(spline(times, degree), encoding="utf-8")
    start = time.monotonic()
    points, _ = read_model_points(tmp_path / "a.step")
    assert size(points) == (1, 1, 1) and len(points) == 6 and time.monotonic() - start < 5


def test_a_file_has_a_size_and_a_time_limit(tmp_path, monkeypatch):
    path = write_step(tmp_path / "a.step", (3, 2, 1))
    monkeypatch.setattr(reader, "MAX_FILE_MB", 1e-4)
    with pytest.raises(ModelError, match="larger than"):
        read_model_points(path)
    monkeypatch.undo()
    monkeypatch.setattr(step_points, "MAX_SECONDS", 0.3)      # a closure for each of 20000 representations
    path.write_text(HEAD + PLACED + nested(1, 1)[len(HEAD + PLACED):] + "".join(
        f"#{2000 + k}=SHAPE_REPRESENTATION('',(#{2001 + k}),#900);" for k in range(20000)), encoding="utf-8")
    start = time.monotonic()
    with pytest.raises(ModelError, match="takes more than 0.3 s"):
        read_model_points(path)
    assert time.monotonic() - start < 5


def test_nothing_but_a_model_error_or_a_cancel_comes_out(tmp_path, monkeypatch):
    path = write_wrl(tmp_path / "a.wrl", (1, 1, 1))
    for error in (RecursionError, MemoryError, OverflowError, TypeError, PermissionError):
        def broken(*_, error=error):
            raise error
        monkeypatch.setattr(reader, "_vrml_points", broken)
        with pytest.raises(ModelError, match=error.__name__):
            read_model_points(path)
    monkeypatch.undo()

    def stop():
        raise Canceled
    monkeypatch.setattr(step_points.time, "monotonic", iter(range(1000)).__next__)
    monkeypatch.setattr(step_points, "MAX_SECONDS", 1e9)
    with pytest.raises(Canceled):
        read_model_points(path, stop)


def test_a_round_body_of_many_points_keeps_its_box_and_does_not_take_long(tmp_path):
    """The hull of points on a circle is slow to find: it is given up, not waited for."""
    t = np.random.default_rng(2).uniform(0, 2 * math.pi, 200_000)
    rows = np.column_stack([np.cos(t), np.sin(t), np.arange(len(t)) % 2])
    (tmp_path / "a.wrl").write_text(
        "Coordinate{point[" + ",".join("%.9g %.9g %.9g" % tuple(p) for p in rows) + "]}", encoding="utf-8")
    start = time.monotonic()
    points, _ = read_model_points(tmp_path / "a.wrl")
    assert size(points) == pytest.approx(np.array([2, 2, 1]) * 2.54, rel=1e-6)
    assert time.monotonic() - start < 10


def test_a_model_is_scaled_then_turned_then_moved():
    cube = np.array(BOX, dtype=float)
    p = place(cube, offset=(10, 20, 30), scale=(4, 2, 1), rotate=(0, 0, 90))
    assert size(p) == pytest.approx((2, 4, 1))
    # KiCad turns by -z: x goes to -y, y to x.
    assert p.min(axis=0) == pytest.approx((10, 16, 30)) and p.max(axis=0) == pytest.approx((12, 20, 31))
    assert size(place(cube, scale=(4, 2, 1), rotate=(90, 0, 0))) == pytest.approx((4, 1, 2))
    assert size(place(cube, scale=(4, 2, 1), rotate=(0, 90, 0))) == pytest.approx((1, 2, 4))
    d = math.sqrt(2)
    assert size(place(cube, rotate=(0, 0, 45))) == pytest.approx((d, d, 1))
    assert cube.max() == 1.0                                   # the points given are not changed


# ---------------------------------------------------------------------- paths

def finder(tmp_path, environ=None, config=None, project=None, variables=None, install=()):
    folder = tmp_path / "proj"
    folder.mkdir(exist_ok=True)
    if project is not None:
        (folder / "b.kicad_pro").write_text(json.dumps({"text_variables": project}), encoding="utf-8")
    dirs = []
    if config is not None:
        dirs = [tmp_path / "9.0"]
        dirs[0].mkdir()
        (dirs[0] / "kicad_common.json").write_text(json.dumps({"environment": {"vars": config}}),
                                                   encoding="utf-8")
    return ModelFinder(folder / "b.kicad_pcb", variables, environ or {}, dirs, install)


def put(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    return path


def test_a_model_path_is_found_through_its_variables(tmp_path):
    lib = put(tmp_path / "lib" / "R.3dshapes" / "r.step")
    root = str(tmp_path / "lib")
    text = "${KICAD9_3DMODEL_DIR}/R.3dshapes/r.step"
    assert finder(tmp_path, environ={"KICAD9_3DMODEL_DIR": root}).find(text) == lib
    # A board of another KiCad version, a library known by its folder, a .wrl gone from the library.
    assert finder(tmp_path, environ={"KICAD10_3DMODEL_DIR": root}).find(text) == lib
    assert finder(tmp_path, install=[root]).find("${KISYS3DMOD}/R.3dshapes/r.wrl") == lib
    # The user's own variables: the project's, KiCad's configured paths, the caller's (first).
    for given in ({"config": {"MY_LIB": root}}, {"project": {"MY_LIB": root}},
                  {"variables": {"MY_LIB": root}, "environ": {"MY_LIB": "/nowhere"}}):
        case = tmp_path / next(iter(given))
        case.mkdir()
        assert finder(case, **given).find("$(MY_LIB)/R.3dshapes/r.step") == lib


def test_relative_and_project_paths_start_at_the_board(tmp_path):
    f = finder(tmp_path)
    own = put(tmp_path / "proj" / "models" / "u.wrl")
    assert f.find("models/u.wrl").samefile(own) and f.find("${KIPRJMOD}/models/u.wrl").samefile(own)
    assert f.find("models\\u.wrl").samefile(own) and f.find(str(own)).samefile(own)


@pytest.mark.parametrize("text, words", [
    ("${NOBODY}/a.wrl", "NOBODY is not set"), ("a.wrl", "not found"),
    ("${KICAD9_3DMODEL_DIR}/a.wrl", "KICAD9_3DMODEL_DIR is not set"), ("kicad-embed://a.step", "embedded"),
])
def test_a_model_not_found_says_why(tmp_path, text, words):
    with pytest.raises(ModelError, match=words):
        finder(tmp_path).find(text)


NETWORK = ["\\\\host\\share\\a.step", "//host/share/a.step", "\\\\?\\UNC\\host\\share\\a.step",
           "\\??\\UNC\\host\\share\\a.step", "http://host/a.step", "file://host/share/a.step", "smb://host/a.wrl",
           "${SHARE}/a.step", "/${NOTHING}/host/share/a.step", "${KICAD9_3DMODEL_DIR}/a.step"]


@pytest.mark.parametrize("text", NETWORK)
def test_a_network_path_from_the_board_is_not_looked_at(tmp_path, monkeypatch, text):
    """On Windows a look alone contacts the host. The project file is as foreign as the board."""
    foreign = {"SHARE": "\\\\host\\share", "NOTHING": "", "KICAD9_3DMODEL_DIR": "//host/share"}
    f = finder(tmp_path, project=foreign)
    looked = []
    monkeypatch.setattr(Path, "is_file", lambda p: looked.append(p) or False)
    monkeypatch.setattr(Path, "stat", lambda p, **_: pytest.fail(f"looked at {p}"))
    with pytest.raises(ModelError, match="network path or a URL"):
        f.find(text)
    assert looked == [] and f.libraries == []


def test_a_library_of_the_users_own_may_be_on_the_network(tmp_path, monkeypatch):
    share = "\\\\server\\lib"
    f = finder(tmp_path, environ={"KICAD9_3DMODEL_DIR": share, "PARTS": share})
    looked = []
    monkeypatch.setattr(Path, "is_file", lambda p: looked.append(p) or True)
    f.find("${KICAD9_3DMODEL_DIR}/a.step")
    f.find("${PARTS}/a.step")
    assert len(looked) == 2 and all("server" in str(p) for p in looked)


def test_an_odd_path_is_not_found_and_does_not_raise(tmp_path):
    grows = {f"V{k}": f"${{V{k + 1}}}" * 40 for k in range(5)}
    f = finder(tmp_path, project=grows)
    for text, words in (("~" + "nobody_here/a.step", "not found"), ("a" * 3000 + ".step", "not found"),
                        ("a\0.step", "not found"), ("${V0}", "longer than")):
        with pytest.raises(ModelError, match=words):
            f.find(text)


# ---------------------------------------------------------------------- parts

def rect(x0, y0, x1, y1, layer="F.CrtYd"):
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return "".join(f'(fp_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer "{layer}"))'
                   for a, b in zip(pts, pts[1:]))


def model(path, offset=(0, 0, 0), scale=(1, 1, 1), rotate=(0, 0, 0), hide=False):
    def xyz(name, v):
        return f"({name} (xyz {v[0]} {v[1]} {v[2]}))"
    return (f'(model "{path}" {"(hide yes)" if hide else ""}{xyz("offset", offset)}{xyz("scale", scale)}'
            f'{xyz("rotate", rotate)})')


def write_parts_board(path, parts, size=(60, 30)):
    """``parts``: (ref, x, y, angle, side, body text); each has two 1 mm pads at x = ±1.5."""
    out = ['(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")',
           '(general (thickness 1.6)) (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
           '(net 0 "") (net 1 "VCC")']
    for n, (ref, x, y, angle, side, body) in enumerate(parts):
        cu = "B.Cu" if side == "bottom" else "F.Cu"
        out.append(f'(footprint "Synthetic:Part" (layer "{cu}") (uuid "fp-{n}") (at {x} {y} {angle})'
                   f'(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab"))')
        out += [f'(pad "{k}" smd rect (at {dx} 0 {angle}) (size 1 1) (layers "{cu}") (net 1 "VCC") '
                f'(uuid "pad-{n}-{k}"))' for k, dx in ((1, -1.5), (2, 1.5))]
        out.append(body + ")")
    out.append(f'(gr_rect (start 0 0) (end {size[0]} {size[1]}) (stroke (width 0.1) (type default)) '
               '(fill none) (layer "Edge.Cuts") (uuid "edge")))')
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def bodies(path, **kw):
    board = Board.open(path)
    finder = ModelFinder(path, None, {}, [], [])
    return {b.name: (b, area) for b, area in part_bodies(board, finder=finder, **kw)}


def test_the_area_is_the_courtyard_or_the_hull_of_the_pads(tmp_path):
    circle = '(fp_circle (center 0 0) (end 2 0) (layer "F.CrtYd"))'
    open_lines = ('(fp_line (start -3 -1) (end 3 -1) (layer "F.CrtYd"))'
                  '(fp_line (start 3 1) (end -3 1) (layer "F.CrtYd"))')
    round_end = ('(fp_line (start 0 -1) (end 2 -1) (layer "F.CrtYd"))'
                 '(fp_line (start 2 -1) (end 2 1) (layer "F.CrtYd"))'
                 '(fp_line (start 2 1) (end 0 1) (layer "F.CrtYd"))'
                 '(fp_arc (start 0 1) (mid -1 0) (end 0 -1) (layer "F.CrtYd"))')
    got = bodies(write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 10, 10, 90, "top", rect(-3, -1, 3, 1)),
        ("U2", 20, 10, 0, "bottom", rect(-3, -2, 3, 2, "B.CrtYd")),
        ("U3", 30, 10, 0, "bottom", rect(-9, -9, 9, 9)), ("U4", 40, 10, 0, "top", circle),
        ("U5", 50, 10, 0, "top", open_lines),
        ("U6", 10, 20, 30, "top", round_end), ("R1", 30, 20, 0, "top", ""),
        ("R1", 40, 20, 0, "top", "")]))
    assert list(got) == ["U1", "U2", "U3", "U4", "U5", "U6", "R1", "R1 (2)"]
    u1, area = got["U1"]
    assert (u1.area_from, u1.side) == ("courtyard", "top") and u1.area_mm2 == pytest.approx(12)
    assert area.bounds == pytest.approx((9, 7, 11, 13))                   # turned with the part
    assert got["U2"][0].side == "bottom" and got["U2"][0].area_mm2 == pytest.approx(24)
    assert got["U3"][0].area_from == "pads" and got["U3"][0].area_mm2 == pytest.approx(4)   # the other side's
    assert got["U4"][0].area_mm2 == pytest.approx(math.pi * 4, rel=0.01)
    assert got["U5"][0].area_mm2 == pytest.approx(12)        # lines that do not close: their hull
    assert got["U6"][0].area_mm2 == pytest.approx(4 + math.pi / 2, rel=0.01)
    r1, area = got["R1 (2)"]
    assert r1.ref == "R1" and area.bounds == pytest.approx((38, 19.5, 42, 20.5))
    assert (r1.x_mm, r1.y_mm) == pytest.approx((40, 20)) and r1.reason == "no 3D model in its footprint"


def test_the_box_follows_the_footprints_models(tmp_path):
    write_wrl(tmp_path / "a.wrl", (3, 2, 1))
    write_step(tmp_path / "b.step", (3, 2, 1))
    (tmp_path / "bad.wrl").write_text("nothing", encoding="utf-8")
    court = rect(-3, -3, 3, 3)
    got = bodies(write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 10, 10, 45, "top", court + model("a.wrl", scale=(2, 1, 1), rotate=(0, 0, -90))),
        ("U2", 20, 10, 0, "bottom", court + model("b.step")),
        ("U3", 30, 10, 0, "top", court + model("a.wrl") + model("b.step", offset=(3, 0, 0))
         + model("b.step", offset=(90, 0, 0), hide=True)),
        ("U4", 40, 10, 0, "top", court + model("gone.step")),
        ("U5", 50, 10, 0, "top", court + model("bad.wrl")),
        ("U6", 10, 20, 0, "top", court + model("a.wrl", hide=True)),
        ("U7", 20, 20, 0, "top", court + model("a.wrl") + model("gone.step")),
        ("U8", 30, 20, 0, "top", court + model("a.wrl", scale=(30, 30, 1)))]))
    one = {k: v[0] for k, v in got.items()}
    assert one["U1"].box_mm == pytest.approx((2, 6, 1)) and one["U1"].volume_mm3 == pytest.approx(12)
    assert one["U1"].model == "a.wrl" and one["U1"].reason == "" and one["U1"].notes == []
    assert one["U2"].box_mm == pytest.approx((3, 2, 1))
    assert one["U3"].box_mm == pytest.approx((6, 2, 1))              # together, the shown ones only
    assert one["U3"].model == "a.wrl, b.step"
    for ref, words in (("U4", "gone.step: its file is not found"), ("U5", "bad.wrl: it holds no points"),
                       ("U6", "hidden")):
        assert one[ref].box_mm is None and one[ref].volume_mm3 is None and words in one[ref].reason
    assert one["U7"].volume_mm3 == pytest.approx(6) and "gone.step" in one["U7"].notes[0]
    assert one["U8"].volume_mm3 is None and "far larger" in one["U8"].reason


@pytest.mark.parametrize("court, scale, words", [        # 36 mm² of courtyard, or 4 mm² of pads
    (True, (5, 5, 1), ""),
    (True, (12, 10, 1), "its box (36 × 20 mm) is far larger than the part's courtyard"),
    (True, (1, 1, 55), ""),
    (True, (1, 1, 65), "its box is 65 mm high, out of proportion to the part's courtyard"),
    (False, (10, 6, 1), ""), (False, (10, 15, 1), "is far larger than the part's pads (4 mm²)"),
    (False, (1, 1, 45), ""), (False, (1, 1, 55), "out of proportion to the part's pads")])
def test_a_box_out_of_proportion_to_its_part_is_no_model(tmp_path, court, scale, words):
    """The limits stay above every footprint of KiCad's libraries; pads alone say less than a courtyard."""
    write_wrl(tmp_path / "a.wrl", (3, 2, 1))
    outline = rect(-3, -3, 3, 3) if court else ""
    body = bodies(write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 30, 30, 0, "top", outline + model("a.wrl", scale=scale))]))["U1"][0]
    assert body.area_mm2 == pytest.approx(36 if court else 4)
    if words:
        assert body.volume_mm3 is None and body.box_mm is None and body.reason.startswith("3D model a.wrl: ")
        assert words in body.reason
    else:
        assert body.volume_mm3 == pytest.approx(6 * math.prod(scale)) and body.reason == ""


@pytest.mark.parametrize("change, words", [
    ({"scale": ("a", "b", "c")}, "its scale in the board file"), ({"scale": ("nan", 1, 1)}, "its scale"),
    ({"offset": ("inf", 0, 0)}, "its offset"), ({"rotate": (0, "x", 0)}, "its rotate"),
    ({"scale": (1e200, 1e200, 1e200)}, "not a finite number"), ({"scale": (0, 1, 1)}, "no volume")])
def test_a_placement_that_is_no_number_is_no_model(tmp_path, change, words):
    write_wrl(tmp_path / "a.wrl", (3, 2, 1))
    got = bodies(write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 10, 10, 0, "top", rect(-3, -3, 3, 3) + model("a.wrl", **change))]))
    body = got["U1"][0]
    assert body.volume_mm3 is None and body.box_mm is None and words in body.reason


def test_a_part_marked_dnp_is_not_fitted(tmp_path):
    write_wrl(tmp_path / "a.wrl", (3, 2, 1))
    court = rect(-3, -3, 3, 3)
    got = bodies(write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 10, 10, 0, "top", "(attr smd)" + court + model("a.wrl")),
        ("U2", 20, 10, 0, "top", "(attr smd dnp)" + court + model("a.wrl")),
        ("U3", 30, 10, 0, "top", "(attr smd exclude_from_bom dnp)" + court)]))
    assert [got[r][0].fitted for r in ("U1", "U2", "U3")] == [True, False, False]
    assert got["U1"][0].reason == "" and "DNP" in got["U2"][0].reason and "DNP" in got["U3"][0].reason
    assert got["U2"][0].volume_mm3 == pytest.approx(6)      # for a user who gives it a volumetric heat


def test_a_board_without_footprints_in_its_file_has_pads_and_no_models():
    from coppernicus.engine.synthetic import strip_board
    got = [b for b, _ in part_bodies(Board(strip_board()))]
    assert [b.name for b in got] == ["J1", "U1"] and all("no 3D models" in b.reason for b in got)
    assert got[0].area_mm2 == pytest.approx(1.5 ** 2)


def test_a_model_without_volume_is_no_model(tmp_path):
    """A flat drawing must not pass for a part without heat capacity."""
    write_wrl(tmp_path / "flat.wrl", (3, 2, 0))
    path = write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 10, 10, 0, "top", rect(-3, -3, 3, 3) + model("flat.wrl"))])
    [body, _] = bodies(path)["U1"]
    assert body.box_mm is None and body.volume_mm3 is None and "no volume" in body.reason
