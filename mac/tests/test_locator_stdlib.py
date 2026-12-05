"""VirtualLocation 核心逻辑与跨端契约测试（仅依赖 Python 标准库）。

运行方式（工程根目录）：
    python -m unittest discover -s mac/tests -p "test_locator_stdlib.py" -v

本文件刻意不导入 pytest / fastapi / httpx，因为目标环境（Windows, Python
3.13.14）未安装任何第三方依赖；``mac/locator.py`` 是纯标准库实现，因此可以
用 ``unittest`` + ``unittest.mock`` 真实执行。``mac/server.py`` 顶部直接
``from fastapi import ...``，无法导入，故改用源码静态契约检查。

测试分组：
- TestValidateCoordinates      坐标校验（含 bool / NaN / Inf / 边界）
- TestBuildCommands            pymobiledevice3 CLI 命令构造（iOS 15.7 语法）
- TestParseDevicesOutput       设备列表输出解析（JSON / 文本 / 畸变输入）
- TestIOSVersionGate           iOS 版本门禁
- TestModelDictShapes          数据模型 to_dict 键集合与类型
- TestLocatorStartLifecycle    start 生命周期与替换目标
- TestLocatorStartFailures     start 错误路径
- TestLocatorStop              stop 顺序与 clear 容错
- TestLocatorStatus            status 进程意外死亡翻转
- TestHealthSnapshot           health 健壮性
- TestServerStaticContract     server.py 静态契约（不导入）
- TestCrossPlatformContract    Mac 输出键 <-> Swift CodingKeys 跨端比对
- TestIOSStaticReview          Info.plist / Swift 单测覆盖 / 恢复逻辑静态审查
"""

from __future__ import annotations

import json
import math
import plistlib
import re
import sys
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Set
from unittest.mock import MagicMock, patch

MAC_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = MAC_ROOT.parent
IOS_ROOT = PROJECT_ROOT / "ios" / "VirtualLocation"
IOS_TESTS_ROOT = PROJECT_ROOT / "ios" / "VirtualLocationTests"

if str(MAC_ROOT) not in sys.path:
    sys.path.insert(0, str(MAC_ROOT))

import locator  # noqa: E402
from config import Config  # noqa: E402

LOCATOR_SOURCE = (MAC_ROOT / "locator.py").read_text(encoding="utf-8")
CONFIG_SOURCE = (MAC_ROOT / "config.py").read_text(encoding="utf-8")
SERVER_SOURCE = (MAC_ROOT / "server.py").read_text(encoding="utf-8")
API_MODELS_SOURCE = (IOS_ROOT / "Models" / "ApiModels.swift").read_text(encoding="utf-8")
LOCATION_CLIENT_SOURCE = (
    IOS_ROOT / "Services" / "LocationClient.swift"
).read_text(encoding="utf-8")
VIEW_MODEL_SOURCE = (
    IOS_ROOT / "ViewModels" / "LocationViewModel.swift"
).read_text(encoding="utf-8")
CONTENT_VIEW_SOURCE = (IOS_ROOT / "Views" / "ContentView.swift").read_text(
    encoding="utf-8"
)
STATE_STORE_SOURCE = (IOS_ROOT / "Services" / "StateStore.swift").read_text(
    encoding="utf-8"
)
SWIFT_TESTS_SOURCE = (
    IOS_TESTS_ROOT / "LocationViewModelTests.swift"
).read_text(encoding="utf-8")

TARGET = locator.LocationTarget(
    latitude=39.9087, longitude=116.3975, name="北京天安门"
)

DEVICE_TEXT = """Available devices:
  UDID: 00008030-001A2B3C4D5E6F70
  Device name: Zhangs iPhone
  iOS version: 15.7
"""

MULTI_DEVICE_TEXT = """Available devices:
  UDID: 00008030-001A2B3C4D5E6F70
  Device name: iPhone A
  iOS version: 15.7
  UDID: 00008030-001A2B3C4D5E6F71
  Device name: iPhone B
  iOS version: 16.0
"""


# ---------------------------------------------------------------------------
# 测试辅助设施
# ---------------------------------------------------------------------------
class FakeCompletedProcess:
    """``subprocess.CompletedProcess`` 的最小替身（不触发任何真实命令）。"""

    def __init__(
        self, returncode: int = 0, stdout: str = "", stderr: str = ""
    ) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def make_config(**overrides: object) -> Config:
    """构造一个把所有超时/轮询间隔压到 0 的测试配置。"""
    values: Dict[str, object] = dict(
        process_poll_interval_seconds=0.0,
        termination_grace_seconds=0.01,
        clear_timeout_seconds=0.1,
        device_list_timeout_seconds=0.1,
        command_timeout_seconds=0.1,
        mount_timeout_seconds=0.1,
    )
    values.update(overrides)
    return Config(**values)  # type: ignore[arg-type]


def fake_process(exit_code: Optional[int] = None) -> MagicMock:
    """构造一个受控的 Popen 替身；``stderr=None`` 让 stderr 排空线程立即结束。"""
    process = MagicMock()
    process.poll.return_value = exit_code
    process.stderr = None
    process.wait.return_value = 0
    return process


def mac_status_keys() -> Set[str]:
    """返回 Mac 端 ``GET /status`` 真实下发的键集合。

    ``InjectionStatus.to_dict()`` 是真实调用的；``server_time`` 由 server.py
    的 /status 端点追加，见 TestServerStaticContract 的静态验证。
    """
    status = locator.InjectionStatus(
        enabled=True,
        target=TARGET,
        process_alive=True,
        started_at="2026-01-01T00:00:00+00:00",
        error=None,
        device_udid="UDID-1",
        ios_version="15.7.1",
        exit_code=None,
    )
    keys = set(status.to_dict().keys())
    keys.add("server_time")
    return keys


def mac_health_keys() -> Set[str]:
    """真实调用 ``Locator.health()``，返回 /health 下发的键集合。"""
    service = locator.Locator(make_config())
    with patch.object(service, "list_devices", return_value=[]), patch.object(
        service, "pymobiledevice3_available", return_value=True
    ):
        return set(service.health().keys())


def server_devices_data_keys() -> Set[str]:
    """静态提取 server.py ``/devices`` 端点 data 字典中的键。"""
    block = re.search(
        r'@app\.get\("/devices"\)(.*?)(?=@app\.)', SERVER_SOURCE, re.DOTALL
    )
    assert block is not None, "未找到 /devices 端点"
    return set(re.findall(r'"(\w+)":', block.group(1)))


def server_location_request_fields() -> Set[str]:
    """静态提取 pydantic ``LocationRequest`` 的字段名。"""
    start = SERVER_SOURCE.index("class LocationRequest(BaseModel):")
    end = SERVER_SOURCE.index("def _envelope(", start)
    block = SERVER_SOURCE[start:end]
    return set(re.findall(r"^\s+(\w+):\s*(?:float|str|int|bool)", block, re.M))


def swift_struct_block(source: str, name: str) -> str:
    """用花括号计数提取指定 Swift struct 的声明体（源码文本）。"""
    match = re.search(r"struct\s+" + re.escape(name) + r"\b[^{]*\{", source)
    assert match is not None, f"Swift struct {name} 未找到"
    start = match.end() - 1
    depth = 0
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start + 1 : index]
    raise AssertionError(f"Swift struct {name} 花括号不平衡")


def swift_expected_keys(source: str, struct_name: str) -> Dict[str, Dict[str, object]]:
    """解析 Swift 模型，返回 ``{属性名: {optional, json_key}}``。

    ``json_key`` 模拟 Swift 合成 ``Decodable`` 实现：有显式 CodingKeys 映射时
    使用映射值，否则使用属性名本身（对应 ``JSONDecoder`` 默认的
    ``.useDefaultKeys`` 策略）。
    """
    block = swift_struct_block(source, struct_name)
    properties: Dict[str, Dict[str, object]] = {}
    for found in re.finditer(
        r"^\s*let\s+(\w+)\s*:\s*([^\n=]+?)\s*(?:=|$)", block, re.MULTILINE
    ):
        properties[found.group(1)] = {"optional": "?" in found.group(2)}

    mapping: Dict[str, str] = {}
    coding_keys = re.search(r"enum\s+CodingKeys[^{]*\{([^}]*)\}", block)
    if coding_keys is not None:
        for found in re.finditer(
            r"case\s+(\w+)\s*(?:=\s*\"([^\"]+)\")?", coding_keys.group(1)
        ):
            mapping[found.group(1)] = found.group(2) or found.group(1)

    for name, info in properties.items():
        info["json_key"] = mapping.get(name, name)
    return properties


# ---------------------------------------------------------------------------
# 1. 坐标校验
# ---------------------------------------------------------------------------
class TestValidateCoordinates(unittest.TestCase):
    """validate_coordinates（locator.py L122-146）。"""

    def test_rejects_boolean_latitude_and_longitude(self) -> None:
        for latitude, longitude in ((True, 0), (0, False), (True, True)):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(locator.LocatorError) as raised:
                    locator.validate_coordinates(latitude, longitude)
                self.assertEqual(
                    raised.exception.code, locator.ErrorCode.INVALID_COORDINATES
                )

    def test_rejects_non_numeric_strings(self) -> None:
        for latitude, longitude in (("abc", "116"), ("39", "???"), ("", "1")):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(locator.LocatorError) as raised:
                    locator.validate_coordinates(latitude, longitude)
                self.assertEqual(
                    raised.exception.code, locator.ErrorCode.INVALID_COORDINATES
                )

    def test_rejects_none_and_containers(self) -> None:
        for latitude, longitude in ((None, 1), ([1], 2), ({"a": 1}, 0)):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(locator.LocatorError) as raised:
                    locator.validate_coordinates(latitude, longitude)
                self.assertEqual(
                    raised.exception.code, locator.ErrorCode.INVALID_COORDINATES
                )

    def test_rejects_nan_and_infinities(self) -> None:
        nan = float("nan")
        inf = float("inf")
        for latitude, longitude in (
            (nan, 0),
            (0, inf),
            (-inf, 0),
            (0, -inf),
            (nan, nan),
            ("nan", 0),
            (0, "inf"),
        ):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(locator.LocatorError) as raised:
                    locator.validate_coordinates(latitude, longitude)
                self.assertEqual(
                    raised.exception.code, locator.ErrorCode.INVALID_COORDINATES
                )

    def test_accepts_all_four_boundary_values(self) -> None:
        cases = (
            ((90, 180), (90.0, 180.0)),
            ((-90, -180), (-90.0, -180.0)),
            ((90, -180), (90.0, -180.0)),
            ((-90, 180), (-90.0, 180.0)),
            ((0, 0), (0.0, 0.0)),
        )
        for given, expected in cases:
            with self.subTest(given=given):
                self.assertEqual(
                    locator.validate_coordinates(*given), expected
                )

    def test_rejects_values_just_outside_range(self) -> None:
        for latitude, longitude in (
            (90.0001, 0),
            (-90.0001, 0),
            (0, 180.0001),
            (0, -180.0001),
            (91, 181),
        ):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(locator.LocatorError) as raised:
                    locator.validate_coordinates(latitude, longitude)
                self.assertEqual(
                    raised.exception.code, locator.ErrorCode.INVALID_COORDINATES
                )

    def test_numeric_strings_are_coerced_to_float(self) -> None:
        self.assertEqual(
            locator.validate_coordinates("39.9087", "116.3975"),
            (39.9087, 116.3975),
        )

    def test_error_is_always_coded_with_invalid_coordinates(self) -> None:
        with self.assertRaises(locator.LocatorError) as raised:
            locator.validate_coordinates(math.nan, 0)
        self.assertEqual(raised.exception.code, "INVALID_COORDINATES")
        self.assertTrue(raised.exception.message)


# ---------------------------------------------------------------------------
# 2. CLI 命令构造（iOS 15.7 关键语法）
# ---------------------------------------------------------------------------
class TestBuildCommands(unittest.TestCase):
    """build_*_command（locator.py L258-290）。"""

    def test_set_command_without_udid_is_exact(self) -> None:
        command = locator.build_set_command(TARGET)
        self.assertEqual(
            command,
            [
                "pymobiledevice3",
                "developer",
                "simulate-location",
                "set",
                "--",
                "39.9087",
                "116.3975",
            ],
        )

    def test_set_command_with_udid_inserts_before_double_dash(self) -> None:
        command = locator.build_set_command(TARGET, "00008030-001A2B3C4D5E6F70")
        self.assertEqual(
            command,
            [
                "pymobiledevice3",
                "developer",
                "simulate-location",
                "set",
                "--udid",
                "00008030-001A2B3C4D5E6F70",
                "--",
                "39.9087",
                "116.3975",
            ],
        )
        self.assertLess(command.index("set"), command.index("--udid"))
        self.assertLess(command.index("--udid"), command.index("--"))

    def test_coordinates_are_positional_arguments_not_flags(self) -> None:
        for udid in ("", "UDID-1"):
            with self.subTest(udid=udid):
                command = locator.build_set_command(TARGET, udid)
                for forbidden in ("--lat", "--lon", "--latitude", "--longitude"):
                    self.assertNotIn(forbidden, command)
                tail = command[command.index("--") + 1 :]
                self.assertEqual(tail, ["39.9087", "116.3975"])

    def test_set_command_formats_coordinate_precision(self) -> None:
        command = locator.build_set_command(
            locator.LocationTarget(latitude=-90.0, longitude=180.0)
        )
        self.assertEqual(command[-2:], ["-90.0", "180.0"])

    def test_set_command_honours_custom_executable(self) -> None:
        command = locator.build_set_command(TARGET, "U", "/opt/bin/pmd3")
        self.assertEqual(command[0], "/opt/bin/pmd3")
        self.assertEqual(command[1:4], ["developer", "simulate-location", "set"])

    def test_clear_command(self) -> None:
        self.assertEqual(
            locator.build_clear_command(),
            ["pymobiledevice3", "developer", "simulate-location", "clear"],
        )
        self.assertEqual(
            locator.build_clear_command("UDID-1"),
            [
                "pymobiledevice3",
                "developer",
                "simulate-location",
                "clear",
                "--udid",
                "UDID-1",
            ],
        )

    def test_devices_and_mount_commands(self) -> None:
        self.assertEqual(
            locator.build_devices_command(), ["pymobiledevice3", "usbmux", "list"]
        )
        self.assertEqual(
            locator.build_mount_command(),
            ["pymobiledevice3", "mounter", "auto-mount"],
        )
        self.assertEqual(
            locator.build_devices_command("/opt/bin/pmd3"),
            ["/opt/bin/pmd3", "usbmux", "list"],
        )
        self.assertEqual(
            locator.build_mount_command("/opt/bin/pmd3"),
            ["/opt/bin/pmd3", "mounter", "auto-mount"],
        )


# ---------------------------------------------------------------------------
# 3. 设备输出解析
# ---------------------------------------------------------------------------
class TestParseDevicesOutput(unittest.TestCase):
    """parse_devices_output（locator.py L157-228）。"""

    def test_json_array(self) -> None:
        text = json.dumps(
            [{"udid": "ABC-1", "name": "iPhone", "ios_version": "15.7.1"}]
        )
        devices = locator.parse_devices_output(text)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].udid, "ABC-1")
        self.assertEqual(devices[0].name, "iPhone")
        self.assertEqual(devices[0].ios_version, "15.7.1")

    def test_json_array_alternative_field_names(self) -> None:
        text = json.dumps(
            [
                {
                    "identifier": "ID-2",
                    "device_name": "iPad",
                    "product_version": "16.2",
                }
            ]
        )
        devices = locator.parse_devices_output(text)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].udid, "ID-2")
        self.assertEqual(devices[0].name, "iPad")
        self.assertEqual(devices[0].ios_version, "16.2")

    def test_json_object_with_devices_key(self) -> None:
        text = json.dumps(
            {
                "devices": [
                    {"udid": "OBJ-1", "name": "iPhone", "version": "15.7"}
                ]
            }
        )
        devices = locator.parse_devices_output(text)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].udid, "OBJ-1")
        self.assertEqual(devices[0].ios_version, "15.7")

    def test_plain_text_lines(self) -> None:
        devices = locator.parse_devices_output(DEVICE_TEXT)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].udid, "00008030-001A2B3C4D5E6F70")
        self.assertEqual(devices[0].name, "Zhangs iPhone")
        self.assertEqual(devices[0].ios_version, "15.7")

    def test_multiple_devices_in_text(self) -> None:
        devices = locator.parse_devices_output(MULTI_DEVICE_TEXT)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].udid, "00008030-001A2B3C4D5E6F70")
        self.assertEqual(devices[1].udid, "00008030-001A2B3C4D5E6F71")
        self.assertEqual(devices[1].ios_version, "16.0")

    def test_empty_and_whitespace_input(self) -> None:
        self.assertEqual(locator.parse_devices_output(""), [])
        self.assertEqual(locator.parse_devices_output("   \n\t\n  "), [])

    def test_malformed_input_never_raises(self) -> None:
        samples = (
            "[{\"udid\": 'ABC'",
            "{'udid': 'X'}",
            "{}",
            "null",
            "[]",
            "12345",
            "\x00\x01\x02",
            "a" * 200,
            "\n\n",
            "[1, 2, \"x\"]",
            "<xml><device/></xml>",
        )
        for text in samples:
            with self.subTest(text=text[:24]):
                result = locator.parse_devices_output(text)
                self.assertIsInstance(result, list)
                for device in result:
                    self.assertIsInstance(device, locator.DeviceInfo)

    def test_json_array_without_udid_is_skipped(self) -> None:
        text = json.dumps([{"name": "no udid"}, {"udid": ""}])
        self.assertEqual(locator.parse_devices_output(text), [])


# ---------------------------------------------------------------------------
# 4. iOS 版本门禁
# ---------------------------------------------------------------------------
class TestIOSVersionGate(unittest.TestCase):
    """ios_major_version / check_ios_version_supported（L231-250）。"""

    def test_major_version_extraction(self) -> None:
        cases = (
            ("15.7.1", 15),
            ("17.0", 17),
            ("iOS 16.3", 16),
            ("18.1 beta", 18),
            ("", None),
            ("abc", None),
            (None, None),
        )
        for version, expected in cases:
            with self.subTest(version=version):
                self.assertEqual(locator.ios_major_version(version), expected)  # type: ignore[arg-type]

    def test_ios_15_7_1_passes_without_raising(self) -> None:
        locator.check_ios_version_supported("15.7.1")

    def test_ios_16_passes_without_raising(self) -> None:
        locator.check_ios_version_supported("16.6")

    def test_empty_version_is_tolerated(self) -> None:
        locator.check_ios_version_supported("")

    def test_ios_17_and_above_raise_coded_error(self) -> None:
        for version in ("17.0", "17.1.2", "18.0", "iOS 20.1"):
            with self.subTest(version=version):
                with self.assertRaises(locator.LocatorError) as raised:
                    locator.check_ios_version_supported(version)
                self.assertEqual(
                    raised.exception.code,
                    locator.ErrorCode.IOS_VERSION_UNSUPPORTED,
                )


# ---------------------------------------------------------------------------
# 5. 数据模型 to_dict
# ---------------------------------------------------------------------------
class TestModelDictShapes(unittest.TestCase):
    """InjectionStatus / LocationTarget / DeviceInfo 的 JSON 形状。"""

    def test_injection_status_keys_and_types(self) -> None:
        status = locator.InjectionStatus(
            enabled=True,
            target=TARGET,
            process_alive=True,
            started_at="2026-01-01T00:00:00+00:00",
            device_udid="UDID-1",
            ios_version="15.7.1",
            exit_code=7,
        )
        payload = status.to_dict()
        self.assertEqual(
            set(payload),
            {
                "enabled",
                "target",
                "target_name",
                "process_alive",
                "started_at",
                "error",
                "device_udid",
                "ios_version",
                "exit_code",
            },
        )
        self.assertIsInstance(payload["enabled"], bool)
        self.assertIsInstance(payload["process_alive"], bool)
        self.assertIsInstance(payload["target"], dict)
        self.assertEqual(payload["target_name"], "北京天安门")
        self.assertIsInstance(payload["started_at"], str)
        self.assertIsInstance(payload["device_udid"], str)
        self.assertIsInstance(payload["ios_version"], str)
        self.assertIsInstance(payload["exit_code"], int)

    def test_injection_status_defaults_are_json_nullable(self) -> None:
        payload = locator.InjectionStatus().to_dict()
        self.assertFalse(payload["enabled"])
        self.assertFalse(payload["process_alive"])
        self.assertIsNone(payload["target"])
        self.assertIsNone(payload["target_name"])
        self.assertIsNone(payload["error"])
        self.assertIsNone(payload["exit_code"])

    def test_location_target_dict(self) -> None:
        payload = TARGET.to_dict()
        self.assertEqual(set(payload), {"lat", "lon", "name"})
        self.assertEqual(payload, {"lat": 39.9087, "lon": 116.3975, "name": "北京天安门"})
        self.assertIsInstance(payload["lat"], float)
        self.assertIsInstance(payload["lon"], float)

    def test_device_info_dict(self) -> None:
        payload = locator.DeviceInfo("U-1", "iPhone", "15.7").to_dict()
        self.assertEqual(set(payload), {"udid", "name", "ios_version"})
        self.assertEqual(
            payload, {"udid": "U-1", "name": "iPhone", "ios_version": "15.7"}
        )

    def test_all_payloads_are_json_serialisable(self) -> None:
        for payload in (
            TARGET.to_dict(),
            locator.DeviceInfo("U").to_dict(),
            locator.InjectionStatus(enabled=True, target=TARGET).to_dict(),
        ):
            with self.subTest(payload=payload):
                json.dumps(payload)


# ---------------------------------------------------------------------------
# 6. start 生命周期
# ---------------------------------------------------------------------------
class TestLocatorStartLifecycle(unittest.TestCase):
    """Locator.start（L453-533）。"""

    def setUp(self) -> None:
        self.service = locator.Locator(make_config())
        self.device = locator.DeviceInfo(
            udid="00008030-001A2B3C4D5E6F70",
            name="iPhone",
            ios_version="15.7.1",
        )

    def _start_patches(self, popen: MagicMock):
        """统一替换外部依赖，让 start 完全在内存中运行。"""
        return (
            patch.object(self.service, "_require_pymobiledevice3"),
            patch.object(self.service, "pymobiledevice3_available", return_value=True),
            patch.object(self.service, "_resolve_device", return_value=self.device),
            patch.object(locator.time, "sleep"),
            patch.object(locator.subprocess, "Popen", popen),
        )

    def test_start_returns_enabled_status_with_correct_target(self) -> None:
        process = fake_process(exit_code=None)
        popen = MagicMock(return_value=process)
        p1, p2, p3, p4, p5 = self._start_patches(popen)
        with p1, p2, p3, p4, p5:
            result = self.service.start(TARGET)

        self.assertTrue(result.enabled)
        self.assertTrue(result.process_alive)
        self.assertIsNotNone(result.started_at)
        self.assertIsNone(result.error)
        self.assertEqual(result.target, TARGET)
        self.assertEqual(result.device_udid, self.device.udid)
        self.assertEqual(result.ios_version, "15.7.1")
        self.assertEqual(result.exit_code, None)

        popen.assert_called_once()
        launched = popen.call_args.args[0]
        self.assertEqual(
            launched,
            locator.build_set_command(TARGET, self.device.udid, "pymobiledevice3"),
        )
        self.assertIn("--udid", launched)
        self.assertEqual(launched[-2:], ["39.9087", "116.3975"])

    def test_start_replacement_terminates_old_process(self) -> None:
        first = fake_process(exit_code=None)
        second = fake_process(exit_code=None)
        popen = MagicMock(side_effect=[first, second])
        p1, p2, p3, p4, p5 = self._start_patches(popen)
        with p1, p2, p3, p4, p5:
            self.service.start(TARGET)
            replacement = locator.LocationTarget(
                latitude=31.24, longitude=121.49, name="上海外滩"
            )
            result = self.service.start(replacement)

        first.terminate.assert_called_once()
        second.terminate.assert_not_called()
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(result.target, replacement)
        self.assertEqual(
            popen.call_args_list[1].args[0][-2:], ["31.24", "121.49"]
        )

    def test_start_uses_real_device_resolution_path(self) -> None:
        """不 mock _resolve_device：从 usbmux 文本一路走到 Popen 命令。"""
        process = fake_process(exit_code=None)
        popen = MagicMock(return_value=process)
        with patch.object(
            locator.shutil, "which", return_value="/usr/local/bin/pymobiledevice3"
        ), patch.object(
            locator.subprocess,
            "run",
            return_value=FakeCompletedProcess(stdout=DEVICE_TEXT),
        ), patch.object(locator.time, "sleep"), patch.object(
            locator.subprocess, "Popen", popen
        ):
            result = self.service.start(TARGET)

        launched = popen.call_args.args[0]
        self.assertEqual(launched[launched.index("--udid") + 1], self.device.udid)
        self.assertEqual(launched[-2:], ["39.9087", "116.3975"])
        self.assertEqual(result.ios_version, "15.7")
        self.assertTrue(result.enabled)

    def test_status_after_successful_start_stays_enabled(self) -> None:
        process = fake_process(exit_code=None)
        popen = MagicMock(return_value=process)
        p1, p2, p3, p4, p5 = self._start_patches(popen)
        with p1, p2, p3, p4, p5:
            self.service.start(TARGET)
            snapshot = self.service.status()
        self.assertTrue(snapshot.enabled)
        self.assertTrue(snapshot.process_alive)

    def test_start_normalises_coordinates_before_building_command(self) -> None:
        target = locator.LocationTarget(latitude="39.9", longitude="116.4")  # type: ignore[arg-type]
        process = fake_process(exit_code=None)
        popen = MagicMock(return_value=process)
        p1, p2, p3, p4, p5 = self._start_patches(popen)
        with p1, p2, p3, p4, p5:
            result = self.service.start(target)
        self.assertEqual(result.target.latitude, 39.9)
        self.assertEqual(popen.call_args.args[0][-2:], ["39.9", "116.4"])


# ---------------------------------------------------------------------------
# 7. start 错误路径
# ---------------------------------------------------------------------------
class TestLocatorStartFailures(unittest.TestCase):
    def setUp(self) -> None:
        self.service = locator.Locator(make_config())

    def test_early_process_exit_raises_injection_failed(self) -> None:
        """注入进程启动后立即退出（poll 返回非 None）。"""
        process = fake_process(exit_code=7)
        with patch.object(self.service, "_require_pymobiledevice3"), patch.object(
            self.service, "pymobiledevice3_available", return_value=True
        ), patch.object(
            self.service,
            "_resolve_device",
            return_value=locator.DeviceInfo("U-1", "iPhone", "15.7"),
        ), patch.object(locator.time, "sleep"), patch.object(
            locator.subprocess, "Popen", return_value=process
        ):
            with self.assertRaises(locator.LocatorError) as raised:
                self.service.start(TARGET)

        self.assertEqual(
            raised.exception.code, locator.ErrorCode.INJECTION_FAILED
        )
        snapshot = self.service.status()
        self.assertFalse(snapshot.enabled)
        self.assertFalse(snapshot.process_alive)
        self.assertEqual(snapshot.exit_code, 7)
        self.assertIn("7", snapshot.error or "")

    def test_missing_pymobiledevice3_raises_coded_error(self) -> None:
        with patch.object(
            self.service, "pymobiledevice3_available", return_value=False
        ):
            with self.assertRaises(locator.LocatorError) as raised:
                self.service.start(TARGET)
        self.assertEqual(
            raised.exception.code, locator.ErrorCode.PYMOBILEDEVICE3_MISSING
        )

    def test_invalid_coordinates_rejected_before_tooling_check(self) -> None:
        bad = locator.LocationTarget(latitude=120.0, longitude=0.0)
        with patch.object(
            self.service, "pymobiledevice3_available"
        ) as availability:
            with self.assertRaises(locator.LocatorError) as raised:
                self.service.start(bad)
        self.assertEqual(
            raised.exception.code, locator.ErrorCode.INVALID_COORDINATES
        )
        availability.assert_not_called()

    def test_ios17_device_is_blocked_before_popen(self) -> None:
        with patch.object(self.service, "_require_pymobiledevice3"), patch.object(
            self.service, "pymobiledevice3_available", return_value=True
        ), patch.object(
            self.service,
            "_resolve_device",
            return_value=locator.DeviceInfo("U-2", "iPhone", "17.1"),
        ), patch.object(locator.subprocess, "Popen") as popen:
            with self.assertRaises(locator.LocatorError) as raised:
                self.service.start(TARGET)
        self.assertEqual(
            raised.exception.code, locator.ErrorCode.IOS_VERSION_UNSUPPORTED
        )
        popen.assert_not_called()


# ---------------------------------------------------------------------------
# 8. stop
# ---------------------------------------------------------------------------
class TestLocatorStop(unittest.TestCase):
    """Locator.stop（L535-561）。"""

    def setUp(self) -> None:
        self.service = locator.Locator(make_config())

    def _running_service(self) -> MagicMock:
        process = fake_process(exit_code=None)
        self.service._process = process
        self.service._status = locator.InjectionStatus(
            enabled=True,
            target=TARGET,
            process_alive=True,
            device_udid="UDID-1",
            ios_version="15.7",
        )
        return process

    def test_stop_terminates_before_clear_and_clears_once(self) -> None:
        process = self._running_service()
        order: List[str] = []
        process.terminate.side_effect = lambda *a, **k: order.append("terminate")
        with patch.object(
            self.service,
            "_run",
            side_effect=lambda *a, **k: order.append("clear"),
        ) as run:
            result = self.service.stop()

        self.assertEqual(order, ["terminate", "clear"])
        process.terminate.assert_called_once()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(
            run.call_args.args[0],
            locator.build_clear_command("UDID-1", "pymobiledevice3"),
        )
        self.assertFalse(result.enabled)
        self.assertIsNone(result.error)
        self.assertIsNone(self.service._process)

    def test_clear_failure_still_returns_disabled_with_error(self) -> None:
        """clear 抛错时：enabled=False，error 承载 warning 文本。

        注：Python 端把警告放在 ``InjectionStatus.error``；server.py 的
        DELETE /location 端点再把它映射为响应里的 ``warning`` 字段。
        """
        self._running_service()
        with patch.object(
            self.service,
            "_run",
            side_effect=locator.LocatorError(
                locator.ErrorCode.CLEAR_FAILED, "模拟定位服务拒绝"
            ),
        ):
            result = self.service.stop()

        self.assertFalse(result.enabled)
        self.assertIsNotNone(result.error)
        self.assertIn("清除模拟定位失败", result.error or "")
        self.assertIn("模拟定位服务拒绝", result.error or "")
        self.assertIn("error", result.to_dict())

    def test_stop_without_process_or_target_skips_clear(self) -> None:
        with patch.object(self.service, "_run") as run:
            result = self.service.stop()
        run.assert_not_called()
        self.assertFalse(result.enabled)

    def test_stop_preserves_device_metadata(self) -> None:
        self._running_service()
        with patch.object(self.service, "_run"):
            result = self.service.stop()
        self.assertEqual(result.device_udid, "UDID-1")
        self.assertEqual(result.ios_version, "15.7")


# ---------------------------------------------------------------------------
# 9. status
# ---------------------------------------------------------------------------
class TestLocatorStatus(unittest.TestCase):
    """Locator.status（L563-582）。"""

    def setUp(self) -> None:
        self.service = locator.Locator(make_config())

    def test_unexpected_process_death_flips_enabled_off(self) -> None:
        process = fake_process(exit_code=9)
        self.service._process = process
        self.service._status = locator.InjectionStatus(
            enabled=True, target=TARGET, process_alive=True
        )

        snapshot = self.service.status()

        self.assertFalse(snapshot.enabled)
        self.assertFalse(snapshot.process_alive)
        self.assertEqual(snapshot.exit_code, 9)
        self.assertIn("已退出", snapshot.error or "")
        self.assertIn("9", snapshot.error or "")
        self.assertIsNone(self.service._process)

    def test_live_process_keeps_enabled(self) -> None:
        process = fake_process(exit_code=None)
        self.service._process = process
        self.service._status = locator.InjectionStatus(
            enabled=True, target=TARGET, process_alive=True
        )
        snapshot = self.service.status()
        self.assertTrue(snapshot.enabled)
        self.assertTrue(snapshot.process_alive)
        self.assertIsNone(snapshot.error)

    def test_no_process_returns_snapshot_unchanged(self) -> None:
        self.service._status = locator.InjectionStatus(enabled=False)
        snapshot = self.service.status()
        self.assertFalse(snapshot.enabled)
        self.assertIsNone(snapshot.error)


# ---------------------------------------------------------------------------
# 10. health
# ---------------------------------------------------------------------------
class TestHealthSnapshot(unittest.TestCase):
    def test_health_keys_and_values(self) -> None:
        service = locator.Locator(make_config())
        with patch.object(service, "list_devices", return_value=[]), patch.object(
            service, "pymobiledevice3_available", return_value=True
        ):
            health = service.health()
        self.assertEqual(
            set(health),
            {
                "status",
                "pymobiledevice3_available",
                "device_count",
                "selected_udid",
                "server_time",
            },
        )
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["device_count"], 0)
        self.assertIsNone(health["selected_udid"])
        self.assertTrue(health["pymobiledevice3_available"])

    def test_health_never_raises_when_device_list_fails(self) -> None:
        service = locator.Locator(make_config())
        with patch.object(
            service,
            "list_devices",
            side_effect=locator.LocatorError(
                locator.ErrorCode.DEVICE_LIST_FAILED, "usbmux 未运行"
            ),
        ), patch.object(
            service, "pymobiledevice3_available", return_value=False
        ):
            health = service.health()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["device_count"], 0)
        self.assertFalse(health["pymobiledevice3_available"])


# ---------------------------------------------------------------------------
# 11. server.py 静态契约（环境缺 fastapi，无法导入）
# ---------------------------------------------------------------------------
class TestServerStaticContract(unittest.TestCase):
    """只读源码文本，不导入 server 模块。"""

    def test_error_code_to_http_status_mapping(self) -> None:
        block = re.search(
            r"_STATUS_CODE_BY_ERROR[^=]*=\s*\{([^}]*)\}", SERVER_SOURCE
        )
        self.assertIsNotNone(block)
        mapping = {
            found.group(1): int(found.group(2))
            for found in re.finditer(
                r"ErrorCode\.(\w+)\s*:\s*(\d+)", block.group(1)  # type: ignore[union-attr]
            )
        }
        self.assertEqual(
            mapping,
            {
                "INVALID_COORDINATES": 400,
                "INVALID_REQUEST": 400,
                "DEVICE_NOT_CONNECTED": 409,
                "DEVICE_NOT_FOUND": 409,
                "DEVICE_LIST_FAILED": 409,
                "IOS_VERSION_UNSUPPORTED": 422,
                "PYMOBILEDEVICE3_MISSING": 503,
                "COMMAND_TIMEOUT": 504,
            },
        )

    def test_envelope_shape_is_uniform(self) -> None:
        self.assertIn('"ok": error is None', SERVER_SOURCE)
        self.assertIn('"data": data', SERVER_SOURCE)
        self.assertIn('"error": error', SERVER_SOURCE)
        self.assertIn('error={"code": code, "message": message}', SERVER_SOURCE)
        self.assertIn("_STATUS_CODE_BY_ERROR.get(code, 500)", SERVER_SOURCE)

    def test_five_endpoints_exist(self) -> None:
        for method, path in (
            ("get", "/health"),
            ("get", "/devices"),
            ("get", "/status"),
            ("post", "/location"),
            ("delete", "/location"),
        ):
            with self.subTest(endpoint=f"{method.upper()} {path}"):
                self.assertRegex(
                    SERVER_SOURCE, rf'@app\.{method}\("{re.escape(path)}"\)'
                )

    def test_location_request_model_fields(self) -> None:
        self.assertEqual(server_location_request_fields(), {"lat", "lon", "name"})
        self.assertIn("max_length=120", SERVER_SOURCE)

    def test_create_app_supports_dependency_injection(self) -> None:
        self.assertIn(
            "def create_app(locator: Optional[Locator] = None)", SERVER_SOURCE
        )
        self.assertIn(
            "service = locator if locator is not None else Locator(config)",
            SERVER_SOURCE,
        )
        self.assertIn("app.state.locator = service", SERVER_SOURCE)

    def test_exception_handlers_cover_three_error_classes(self) -> None:
        for target in ("LocatorError", "RequestValidationError", "Exception"):
            with self.subTest(target=target):
                self.assertIn(f"@app.exception_handler({target})", SERVER_SOURCE)

    def test_status_endpoint_appends_server_time(self) -> None:
        self.assertIn('snapshot["server_time"]', SERVER_SOURCE)
        self.assertIn("service.status().to_dict()", SERVER_SOURCE)

    def test_delete_endpoint_returns_message_and_warning(self) -> None:
        self.assertIn('"message": "虚拟定位已关闭。"', SERVER_SOURCE)
        self.assertIn('data["warning"] = snapshot.error', SERVER_SOURCE)
        self.assertIn('"enabled": False', SERVER_SOURCE)


# ---------------------------------------------------------------------------
# 12. 跨端契约：Mac 输出键 <-> Swift CodingKeys
# ---------------------------------------------------------------------------
class TestCrossPlatformContract(unittest.TestCase):
    """把 Python 真实 to_dict()/health() 输出与 Swift 模型逐键比对。

    Swift ``Decodable`` 对未显式映射的属性使用属性名本身作为 JSON key
    （LocationClient 的 JSONDecoder 未配置 keyDecodingStrategy）。非 optional
    属性一旦 key 不匹配，整个响应会解码失败，因此这里只把非 optional 属性
    视为"必须命中"；optional 属性单独检查映射一致性。
    """

    def test_status_required_keys_match_mac_response(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "ServerStatusPayload")
        keys = mac_status_keys()
        for name, info in properties.items():
            if info["optional"]:
                continue
            with self.subTest(property=name):
                self.assertIn(
                    info["json_key"],
                    keys,
                    f"[跨端契约 BUG] ServerStatusPayload.{name} 期望 JSON 键 "
                    f"'{info['json_key']}'，但 Mac 端 /status 实际下发 {sorted(keys)}；"
                    f"非 optional 属性缺失会导致 Swift 解码 keyNotFound。",
                )

    def test_health_required_keys_match_mac_response(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "HealthPayload")
        keys = mac_health_keys()
        for name, info in properties.items():
            if info["optional"]:
                continue
            with self.subTest(property=name):
                self.assertIn(
                    info["json_key"],
                    keys,
                    f"[跨端契约 BUG] HealthPayload.{name} 期望 JSON 键 "
                    f"'{info['json_key']}'，但 Mac 端 /health 实际下发 {sorted(keys)}；"
                    f"非 optional 属性缺失会导致 Swift 解码 keyNotFound。",
                )

    def test_status_optional_field_mappings_are_consistent(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "ServerStatusPayload")
        keys = mac_status_keys()
        optional = {n: i for n, i in properties.items() if i["optional"]}
        self.assertTrue(optional, "应至少存在一个 optional 字段")
        for name, info in optional.items():
            with self.subTest(property=name):
                self.assertIn(info["json_key"], keys)

    def test_target_payload_keys_match_location_target(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "ServerTargetPayload")
        self.assertEqual(
            {str(i["json_key"]) for i in properties.values()},
            set(TARGET.to_dict().keys()),
        )
        self.assertEqual(
            {str(i["json_key"]) for i in properties.values()},
            {"lat", "lon", "name"},
        )

    def test_device_payload_keys_match_device_info(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "DevicePayload")
        self.assertEqual(
            {str(i["json_key"]) for i in properties.values()},
            set(locator.DeviceInfo("U").to_dict().keys()),
        )

    def test_post_body_matches_pydantic_location_request(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "LocationRequestPayload")
        self.assertEqual(
            {str(i["json_key"]) for i in properties.values()},
            server_location_request_fields(),
        )

    def test_envelope_keys_match_server(self) -> None:
        properties = swift_expected_keys(API_MODELS_SOURCE, "ApiEnvelope")
        self.assertEqual(
            {str(i["json_key"]) for i in properties.values()},
            {"ok", "data", "error"},
        )

    def test_devices_inner_payload_keys_match_server(self) -> None:
        properties = swift_expected_keys(LOCATION_CLIENT_SOURCE, "DeviceListPayload")
        self.assertEqual(
            {str(i["json_key"]) for i in properties.values()},
            server_devices_data_keys(),
        )

    def test_pymobiledevice3_available_and_selected_udid_keys(self) -> None:
        health = swift_expected_keys(API_MODELS_SOURCE, "HealthPayload")
        self.assertEqual(
            health["pymobiledevice3Available"]["json_key"],
            "pymobiledevice3_available",
        )
        devices = swift_expected_keys(LOCATION_CLIENT_SOURCE, "DeviceListPayload")
        self.assertEqual(devices["selectedUdid"]["json_key"], "selected_udid")
        self.assertIn("pymobiledevice3_available", mac_health_keys())
        self.assertIn("selected_udid", server_devices_data_keys())

    def test_delete_message_key_is_consumed(self) -> None:
        message = swift_expected_keys(API_MODELS_SOURCE, "MessagePayload")
        self.assertIn("message", {str(i["json_key"]) for i in message.values()})
        self.assertIn('"message": "虚拟定位已关闭。"', SERVER_SOURCE)

    def test_delete_warning_is_surfaced_to_the_user(self) -> None:
        """PRD 要求失败提示：server 下发的 clear 警告必须能被 iOS 消费。"""
        self.assertIn(
            'data["warning"] = snapshot.error',
            SERVER_SOURCE,
            "server.py 应在 clear 失败时下发 warning",
        )
        message = swift_expected_keys(API_MODELS_SOURCE, "MessagePayload")
        keys = {str(i["json_key"]) for i in message.values()}
        self.assertIn(
            "warning",
            keys,
            "[跨端契约 BUG] DELETE /location 返回 data.warning（清除模拟定位失败），"
            "但 MessagePayload 未声明 warning；用户看不到任何失败提示"
            "（PRD 要求失败提示）。",
        )
        # T03 回归：disable() 不得丢弃 clearLocation 返回值，且要落地到 UI 状态。
        self.assertIn(
            "let payload = try await client.clearLocation(baseURL: baseURL)",
            VIEW_MODEL_SOURCE,
        )
        self.assertNotIn(
            "_ = try await client.clearLocation",
            VIEW_MODEL_SOURCE,
            "disable() 不得丢弃 clearLocation 的返回值",
        )
        self.assertIn("status.errorMessage = payload.warning", VIEW_MODEL_SOURCE)
        self.assertIn("inlineError = payload.warning", VIEW_MODEL_SOURCE)

    def test_server_extra_diagnostic_keys_are_safely_ignored(self) -> None:
        """exit_code / server_time 由 Mac 端额外下发，Swift 未声明。

        Swift Decodable 默认忽略未知键，属于"信息未利用"而非解码失败，
        不阻断功能；此处记录为已知设计取舍。
        """
        properties = swift_expected_keys(API_MODELS_SOURCE, "ServerStatusPayload")
        swift_keys = {str(i["json_key"]) for i in properties.values()}
        extras = {"exit_code", "server_time"}
        self.assertTrue(extras.issubset(mac_status_keys()))
        self.assertTrue(extras.isdisjoint(swift_keys))
        self.assertTrue(
            all(properties[n]["optional"] for n in ("target", "error")),
            "未知键不应影响其他字段解码",
        )


# ---------------------------------------------------------------------------
# 13. iOS 工程静态审查
# ---------------------------------------------------------------------------
class TestIOSStaticReview(unittest.TestCase):
    def test_info_plist_required_privacy_and_network_keys(self) -> None:
        with (IOS_ROOT / "Info.plist").open("rb") as handle:
            plist = plistlib.load(handle)
        self.assertTrue(plist.get("NSLocationWhenInUseUsageDescription"))
        self.assertTrue(plist.get("NSLocalNetworkUsageDescription"))
        ats = plist.get("NSAppTransportSecurity", {})
        self.assertIs(ats.get("NSAllowsLocalNetworking"), True)
        self.assertIs(ats.get("NSAllowsArbitraryLoads"), False)

    def test_swift_view_model_suite_has_eighteen_cases(self) -> None:
        """T03 后 11 个存量用例 + 7 个真实 JSON 解码回归用例 = 18。"""
        names = re.findall(r"func\s+(test\w+)\s*\(", SWIFT_TESTS_SOURCE)
        self.assertEqual(len(names), 18, f"实际用例：{names}")

    def test_swift_tests_cover_all_required_scenarios(self) -> None:
        names = set(re.findall(r"func\s+(test\w+)\s*\(", SWIFT_TESTS_SOURCE))
        required = {
            # Round 1 存量 8 类场景（11 例）
            "testRestoreStateDoesNotClaimEnabledWhenServerUnreachable",
            "testSyncWithServerMarksPendingUntilLocationVerified",
            "testLocationWithinTolerancePromotesToActive",
            "testLocationOutsideToleranceStaysPending",
            "testInvalidCoordinatesAreRejectedBeforeNetworkCall",
            "testNonNumericCoordinatesAreRejected",
            "testEnableSuccessPersistsIntentAndTarget",
            "testPermissionDeniedBlocksEnable",
            "testIOS17IsRejectedLocally",
            "testDisableClearsIntentAndStopsUpdates",
            "testBusinessErrorIsMappedToFriendlyMessage",
            # T03 新增：真实 Mac JSON 解码回归（不绕过 JSONDecoder）
            "testServerStatusPayloadDecodesRealMacJSON",
            "testStatusEnvelopeDecodesRealMacJSON",
            "testHealthPayloadDecodesRealMacJSON",
            "testMessagePayloadDecodesWarning",
            "testMessagePayloadWithoutWarningDecodesNil",
            "testDevicePayloadDecodesRealMacJSON",
            "testDisableSurfacesClearWarningWithoutFailing",
        }
        self.assertTrue(
            required.issubset(names), f"缺失用例：{sorted(required - names)}"
        )

    def test_new_decoding_tests_use_bare_decoder_and_real_snake_case_json(self) -> None:
        """验证新增解码回归用例不是假通过：必须用裸 JSONDecoder 喂 snake_case 键。"""
        self.assertGreaterEqual(
            SWIFT_TESTS_SOURCE.count("JSONDecoder().decode"),
            6,
            "至少 6 个模型/包络解码用例应直接调用裸 JSONDecoder",
        )
        for key in (
            '"process_alive"',
            '"device_count"',
            '"pymobiledevice3_available"',
            '"ios_version"',
            '"warning"',
            '"message"',
        ):
            with self.subTest(key=key):
                self.assertIn(key, SWIFT_TESTS_SOURCE)
        # 修复前必然失败的关键断言：processAlive / deviceCount 来自解码结果
        self.assertIn("XCTAssertTrue(payload.processAlive)", SWIFT_TESTS_SOURCE)
        self.assertIn("XCTAssertEqual(payload.deviceCount, 1)", SWIFT_TESTS_SOURCE)
        # 该用例验证的是 disable() 把 warning 落地到 UI 状态，而非模型解码断言。
        self.assertIn(
            "XCTAssertEqual(viewModel.status.errorMessage, warning)",
            SWIFT_TESTS_SOURCE,
        )
        self.assertIn(
            "XCTAssertEqual(viewModel.inlineError, warning)", SWIFT_TESTS_SOURCE
        )

    def test_message_payload_legacy_construction_still_valid(self) -> None:
        """MessagePayload(message: "ok") 存量构造点必须在自定义 init 下仍合法。"""
        self.assertIn(
            "init(message: String? = nil, warning: String? = nil)",
            API_MODELS_SOURCE,
            "自定义 init 需为两个参数都提供默认值，否则存量单参数构造点不编译",
        )
        self.assertIn('MessagePayload(message: "ok")', SWIFT_TESTS_SOURCE)
        self.assertIn("init(from decoder: Decoder) throws", API_MODELS_SOURCE)
        self.assertIn(
            "decodeIfPresent(String.self, forKey: .warning)", API_MODELS_SOURCE
        )

    def test_test_target_is_still_referenced_in_pbxproj(self) -> None:
        """T03 未新建文件，测试文件仍应在 Xcode 工程中被引用。"""
        pbxproj = (
            PROJECT_ROOT / "ios" / "VirtualLocation.xcodeproj" / "project.pbxproj"
        ).read_text(encoding="utf-8")
        self.assertIn("LocationViewModelTests.swift", pbxproj)

    def test_500m_tolerance_is_consistent_across_both_sides(self) -> None:
        self.assertIn("toleranceMeters: 500", SWIFT_TESTS_SOURCE)
        self.assertIn("XCTAssertLessThan(viewModel.status.deviationMeters ?? .infinity, 500)", SWIFT_TESTS_SOURCE)
        self.assertIn("default_tolerance_meters: float = 500.0", CONFIG_SOURCE)

    def test_restore_and_foreground_use_server_status_as_authority(self) -> None:
        # 启动恢复：restoreState -> syncWithServer -> fetchStatus
        self.assertRegex(
            VIEW_MODEL_SOURCE,
            r"func restoreState\(\)[\s\S]{0,1400}syncWithServer\(\)",
        )
        self.assertIn(
            "let payload = try await client.fetchStatus(baseURL: baseURL)",
            VIEW_MODEL_SOURCE,
        )
        # 网络失败：显示"离线（上次已知状态…）"且绝不声称已开启
        self.assertIn("status.switchState = .offline", VIEW_MODEL_SOURCE)
        self.assertIn("上次已知状态", VIEW_MODEL_SOURCE)
        failure = re.search(
            r"private func applySyncFailure[\s\S]*?\n    \}", VIEW_MODEL_SOURCE
        )
        self.assertIsNotNone(failure)
        self.assertNotIn(
            "serverEnabled = true",
            failure.group(0),  # type: ignore[union-attr]
            "applySyncFailure 不得把 serverEnabled 置为 true",
        )
        # 生效判定以服务端为准，不单凭设备位置推断
        self.assertIn("guard status.serverEnabled else { return }", VIEW_MODEL_SOURCE)
        # 回前台与手动同步都会重新拉取 /status
        self.assertIn("viewModel.restoreState()", CONTENT_VIEW_SOURCE)
        self.assertIn("didBecomeActiveNotification", CONTENT_VIEW_SOURCE)
        self.assertIn(
            "Task { await viewModel.syncWithServer() }", CONTENT_VIEW_SOURCE
        )
        # 持久化层只保存意图/输入，不把开关状态当作权威
        self.assertIn("userIntentEnabled", STATE_STORE_SOURCE)

    def test_decoder_uses_default_keys_strategy(self) -> None:
        """确认 LocationClient 未配置 keyDecodingStrategy（契约判定前提）。"""
        self.assertIn("self.decoder = JSONDecoder()", LOCATION_CLIENT_SOURCE)
        self.assertNotIn("keyDecodingStrategy", LOCATION_CLIENT_SOURCE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
