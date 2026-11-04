"""Work-parameter mileage parsing and display mapping regressions."""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import read_mfl_work_mileage
from desktop_app import ReplayWindow


with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / 'workparaminfo.dat'
    assert not read_mfl_work_mileage(path)['available']
    for direction, expected in [('增里程', 1), ('减里程', -1)]:
        header = bytearray(440)
        header[40:49] = b'1310.6947'
        encoded = direction.encode('utf-8')
        header[420:420 + len(encoded)] = encoded
        path.write_bytes(header)
        parsed = read_mfl_work_mileage(path)
        assert parsed['startKm'] == 1310.6947
        assert parsed['directionSign'] == expected
    path.write_bytes(b'short')
    assert not read_mfl_work_mileage(path)['available']

segment = dict(name='EX01', globalStartUnits=0, globalEndUnits=20000,
               firstIndex=700, lineMileage=dict(available=True, startKm=1310.6947, directionSign=1))
owner = SimpleNamespace(
    mileage_source_combo=SimpleNamespace(currentData=lambda: 'dat'),
    manifest=dict(coordinate=dict(scaleMmPerUnit=0.5, directionSign=1),
                  joint=dict(mflGlobalIndexUnits=100), mfl=dict(segments=[segment])))
display = ReplayWindow.format_display_mileage
assert display(owner, -0.05) == '1310+694.700'
assert display(owner, 0.95) == '1310+695.700'
segment['lineMileage']['directionSign'] = -1
assert display(owner, 0.95) == '1310+693.700'
segment['lineMileage']['startKm'] = -0.0072
assert display(owner, -0.05) == '-0+007.200'
segment['lineMileage']['available'] = False
assert '无线路里程' in display(owner, 0)
segment['lineMileage'].update(available=True, startKm=1.9999996, directionSign=1)
assert display(owner, -0.05) == '2+000.000'
owner.manifest['coordinate']['directionSign'] = -1
assert display(owner, 0.05) == '2+000.000'
print('PASS work parameters, start offset, increase/decrease, negative, rounding, reverse axis, missing metadata')

parse = ReplayWindow.parse_line_mileage
assert parse('1310+694.7') == parse('1310.6947 km')
assert parse('-0+007.2') == -7.2
for invalid in ('', 'nan', '1310+1000', 'hello', '1m'):
    try:
        parse(invalid)
    except ValueError:
        pass
    else:
        raise AssertionError(invalid)
segment['lineMileage'].update(startKm=1310.6947, directionSign=1)
owner.manifest['coordinate']['directionSign'] = 1
targets = ReplayWindow.line_mileage_targets
assert abs(targets(owner.manifest, parse('1310+695.7'))[0][1] - 0.95) < 1e-6
segment['lineMileage']['directionSign'] = -1
assert abs(targets(owner.manifest, parse('1310+693.7'))[0][1] - 0.95) < 1e-6
assert targets(owner.manifest, parse('1400')) == []
owner.manifest['mfl']['segments'].append(dict(segment, name='EX02'))
assert len(targets(owner.manifest, parse('1310+693.7'))) == 2
owner.manifest['coordinate']['directionSign'] = -1
assert abs(targets(owner.manifest, parse('1310+693.7'))[0][1] + 0.95) < 1e-6
print('PASS line jump parsing, inverse mapping, decreasing, overlap, outside range, reverse axis')
