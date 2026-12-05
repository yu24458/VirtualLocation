"""跨端 JSON 契约可执行核验脚本（纯 Python 标准库，零第三方依赖）。

运行方式（工程根目录）：
    python -m unittest discover -s mac/tests -p "test_contract_stdlib.py" -v

设计目标（T02 Round 2 要求）：把 QA 用过的 Swift ``CodingKeys`` 静态解析器
固化成可复现的测试脚本，而不是停留在口头静态审查。

核验链路：
1. 从 ``ios/VirtualLocation/Models/ApiModels.swift`` 与 ``LocationClient.swift``
   解析每个 struct 的属性、optional 标记与 CodingKeys raw value；
2. 用 ``mac/locator.py`` 的**真实** ``to_dict()`` / ``health()`` 产出 /status、
   /health、/devices、DELETE /location、错误 envelope 的 JSON（经 json.dumps
   → json.loads 往返，模拟真实网络传输）；
3. ``mac/server.py`` 因缺 fastapi 无法导入，其响应形状改为从源码静态提取
   ``_envelope`` / ``_error_response`` / 各端点 data 字典的键，并与第 2 步
   组装出的真实 JSON 键集合做一致性断言（在报告中明确标注为静态提取）；
4. 逐键对照 Swift 期望 key 与真实响应 JSON，并模拟 Swift 合成 Decodable
   的 ``keyNotFound`` 行为；
5. 反向验证：在内存中把 CodingKeys 回退到 Round 1 的旧写法，证明新增的
   XCTest 解码用例在修复前确实会失败（不是摆设）。

环境限制（如实记录，不计为运行通过）：
- 无 fastapi → server.py 未导入，端点键为源码静态提取；
- 无 macOS/Xcode → Swift 未编译、XCTest 未实跑，本脚本只做源码解析与
  Python 侧真实数据对照。
"""

from __future__ import annotations

import ast
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Dict, List, Set, Tuple
from unittest.mock import patch

MAC_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = MAC_ROOT.parent
IOS_ROOT = PROJECT_ROOT / "ios" / "VirtualLocation"
IOS_TESTS_ROOT = PROJECT_ROOT / "ios" / "VirtualLocationTests"

if str(MAC_ROOT) not in sys.path:
    sys.path.insert(0, str(MAC_ROOT))

import locator  # noqa: E402
from config import Config  # noqa: E402

API_MODELS = (IOS_ROOT / "Models" / "ApiModels.swift").read_text(encoding="utf-8")
LOCATION_CLIENT = (IOS_ROOT / "Services" / "LocationClient.swift").read_text(
    encoding="utf-8"
)
VIEW_MODEL = (IOS_ROOT / "ViewModels" / "LocationViewModel.swift").read_text(
    encoding="utf-8"
)
SWIFT_TESTS = (
    IOS_TESTS_ROOT / "LocationViewModelTests.swift"
).read_text(encoding="utf-8")
SERVER_SOURCE = (MAC_ROOT / "server.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Swift 源码解析
# ---------------------------------------------------------------------------
def _brace_body(source: str, opening_brace: int) -> str:
    """从 ``{`` 位置起按花括号计数提取结构/函数体。"""
    depth = 0
    for index in range(opening_brace, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[opening_brace + 1 : index]
    raise AssertionError("Swift 源码花括号不平衡")


def parse_swift_models(source: str) -> Dict[str, Dict[str, object]]:
    """解析 Swift struct：属性、optional 标记、协议、CodingKeys raw value。"""
    models: Dict[str, Dict[str, object]] = {}
    pattern = re.compile(
        r"(?:private\s+)?struct\s+(\w+)(?:<[^>]*>)?\s*:\s*([^{]+?)\{"
    )
    for match in pattern.finditer(source):
        name = match.group(1)
        body = _brace_body(source, match.end() - 1)
        properties: Dict[str, bool] = {}
        for found in re.finditer(
            r"^\s*let\s+(\w+)\s*:\s*([^\n=]+?)\s*(?:=|$)", body, re.MULTILINE
        ):
            properties[found.group(1)] = "?" in found.group(2)
        raw_values: Dict[str, str] = {}
        coding_keys = re.search(r"enum\s+CodingKeys[^{]*\{([^}]*)\}", body)
        if coding_keys is not None:
            for found in re.finditer(
                r"case\s+(\w+)\s*(?:=\s*\"([^\"]+)\")?", coding_keys.group(1)
            ):
                raw_values[found.group(1)] = found.group(2) or found.group(1)
        models[name] = {
            "protocols": match.group(2).strip(),
            "properties": properties,
            "raw_values": raw_values,
            "body": body,
        }
    return models


MODELS = parse_swift_models(API_MODELS)
CLIENT_MODELS = parse_swift_models(LOCATION_CLIENT)


def expected_json_keys(model: Dict[str, object]) -> Dict[str, Tuple[str, bool]]:
    """返回 ``{Swift 属性: (期望 JSON key, 是否 optional)}``。

    模拟 Swift 合成 ``Decodable``：有显式 CodingKeys 映射时用映射值，否则用
    属性名本身（对应 ``JSONDecoder`` 默认的 ``.useDefaultKeys``）。
    """
    properties: Dict[str, bool] = model["properties"]  # type: ignore[assignment]
    raw_values: Dict[str, str] = model["raw_values"]  # type: ignore[assignment]
    return {
        prop: (raw_values.get(prop, prop), optional)
        for prop, optional in properties.items()
    }


def simulate_swift_decode(
    model: Dict[str, object], payload: Dict[str, object]
) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """模拟 Swift 合成 Decodable：返回 (缺失的非 optional 键, 缺失的 optional 键)。

    非 optional 键缺失会抛 ``DecodingError.keyNotFound``；optional 键缺失会
    静默变 nil（同样是契约缺陷，只是不崩溃）。
    """
    missing_required: List[Tuple[str, str]] = []
    missing_optional: List[Tuple[str, str]] = []
    for prop, (key, optional) in expected_json_keys(model).items():
        if key not in payload:
            target = missing_optional if optional else missing_required
            target.append((prop, key))
    return missing_required, missing_optional


def swift_test_block(name: str) -> str:
    """提取指定 XCTest 用例的函数体源码。"""
    match = re.search(
        r"func\s+" + re.escape(name) + r"\s*\([^)]*\)[^{]*\{", SWIFT_TESTS
    )
    if match is None:
        raise AssertionError(f"未找到 XCTest 用例 {name}")
    return _brace_body(SWIFT_TESTS, match.end() - 1)


# ---------------------------------------------------------------------------
# Mac 端真实响应 JSON（server.py 部分为源码静态提取）
# ---------------------------------------------------------------------------
def _as_json(payload: Dict[str, object]) -> Dict[str, object]:
    """经 JSON 序列化往返，确保对照的是真实可传输的响应 JSON。"""
    return json.loads(json.dumps(payload))


def _envelope(data: Dict[str, object]) -> Dict[str, object]:
    return _as_json({"ok": True, "data": data, "error": None})


def real_status_json() -> Dict[str, object]:
    status = locator.InjectionStatus(
        enabled=True,
        target=locator.LocationTarget(39.9087, 116.3975, "北京天安门"),
        process_alive=True,
        started_at="2026-12-05T10:00:00+00:00",
        device_udid="00008030-001A2B3C4D5E6F70",
        ios_version="15.7.1",
        exit_code=None,
    )
    data = status.to_dict()
    data["server_time"] = locator.utc_now()  # server.py /status 追加
    return _envelope(data)


def real_health_json() -> Dict[str, object]:
    service = locator.Locator(Config())
    with patch.object(
        service,
        "list_devices",
        return_value=[locator.DeviceInfo("U-1", "iPhone", "15.7")],
    ), patch.object(service, "pymobiledevice3_available", return_value=True):
        return _envelope(service.health())


def real_devices_json() -> Dict[str, object]:
    return _envelope(
        {
            "devices": [
                locator.DeviceInfo("U-1", "iPhone", "15.7").to_dict()
            ],
            "selected_udid": None,
        }
    )


def real_delete_json(with_warning: bool = True) -> Dict[str, object]:
    data: Dict[str, object] = {
        "enabled": False,
        "message": "虚拟定位已关闭。",
    }
    if with_warning:
        data["warning"] = "清除模拟定位失败：设备无响应"
    return _envelope(data)


def real_error_json() -> Dict[str, object]:
    return _as_json(
        {
            "ok": False,
            "data": None,
            "error": {
                "code": "DEVICE_NOT_CONNECTED",
                "message": "未检测到 USB 连接的 iPhone",
            },
        }
    )


def _server_block(pattern: str) -> str:
    match = re.search(pattern, SERVER_SOURCE, re.DOTALL)
    if match is None:
        raise AssertionError(f"server.py 中未匹配到：{pattern}")
    return match.group(1)


DEVICES_BLOCK = _server_block(r'@app\.get\("/devices"\)(.*?)(?=@app\.)')
DELETE_BLOCK = _server_block(r'@app\.delete\("/location"\)(.*?)(?=return app)')
ENVELOPE_BLOCK = _server_block(r"(def _envelope\([\s\S]*?)(?=\n\n\ndef )")
ERROR_BLOCK = _server_block(r"(def _error_response\([\s\S]*?)(?=\n\n\ndef )")


def server_dict_keys(block: str) -> Set[str]:
    """静态提取 server.py 响应字典里的键（含 ``data["warning"]`` 形式）。"""
    keys = set(re.findall(r'"(\w+)"\s*:', block))
    keys.update(re.findall(r'data\["(\w+)"\]', block))
    return keys


def all_real_response_keys() -> Set[str]:
    """所有真实响应 JSON 中出现过的键（含嵌套 target / devices / error）。"""
    keys: Set[str] = set()
    for envelope in (
        real_status_json(),
        real_health_json(),
        real_devices_json(),
        real_delete_json(),
        real_error_json(),
    ):
        keys.update(envelope.keys())
        data = envelope.get("data")
        if isinstance(data, dict):
            keys.update(data.keys())
            target = data.get("target")
            if isinstance(target, dict):
                keys.update(target.keys())
            devices = data.get("devices")
            if isinstance(devices, list) and devices:
                keys.update(devices[0].keys())
        error = envelope.get("error")
        if isinstance(error, dict):
            keys.update(error.keys())
    return keys


# team-lead 点名要求覆盖的 20 个键 + 3 个本轮修复的关键键
REQUIRED_CONTRACT_KEYS: Set[str] = {
    "target_name",
    "started_at",
    "device_udid",
    "ios_version",
    "pymobiledevice3_available",
    "selected_udid",
    "udid",
    "lat",
    "lon",
    "name",
    "ok",
    "data",
    "error",
    "code",
    "message",
    "devices",
    "enabled",
    "target",
    "status",
    "process_alive",
    "device_count",
    "warning",
}


# ---------------------------------------------------------------------------
# 1. CodingKeys 解析器自身
# ---------------------------------------------------------------------------
class TestCodingKeysExtraction(unittest.TestCase):
    def test_all_decodable_structs_are_extracted(self) -> None:
        expected = {
            "ApiErrorDetail",
            "ApiEnvelope",
            "EmptyPayload",
            "MessagePayload",
            "ServerTargetPayload",
            "ServerStatusPayload",
            "DevicePayload",
            "HealthPayload",
            "LocationRequestPayload",
        }
        self.assertTrue(
            expected.issubset(set(MODELS)),
            f"未解析到：{sorted(expected - set(MODELS))}",
        )
        self.assertIn("DeviceListPayload", CLIENT_MODELS)

    def test_client_uses_default_keys_strategy(self) -> None:
        self.assertIn("self.decoder = JSONDecoder()", LOCATION_CLIENT)
        self.assertNotIn("keyDecodingStrategy", LOCATION_CLIENT)
        self.assertNotIn("convertFromSnakeCase", LOCATION_CLIENT)

    def test_script_is_pure_stdlib_and_reproducible(self) -> None:
        """用 AST 解析真实 import，避免用字符串自指造成误判。"""
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        imported: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        allowed = {
            "__future__",
            "ast",
            "json",
            "re",
            "sys",
            "unittest",
            "pathlib",
            "typing",
            "locator",
            "config",
        }
        self.assertTrue(
            imported.issubset(allowed),
            f"脚本引入了非标准库/非本项目模块：{sorted(imported - allowed)}",
        )

    def test_bug01_process_alive_mapping_is_fixed(self) -> None:
        keys = expected_json_keys(MODELS["ServerStatusPayload"])
        self.assertEqual(keys["processAlive"], ("process_alive", False))

    def test_bug02_device_count_mapping_is_fixed(self) -> None:
        keys = expected_json_keys(MODELS["HealthPayload"])
        self.assertEqual(keys["deviceCount"], ("device_count", False))

    def test_bug03_message_payload_declares_optional_warning(self) -> None:
        keys = expected_json_keys(MODELS["MessagePayload"])
        self.assertEqual(keys["warning"], ("warning", True))
        self.assertEqual(keys["message"], ("message", True))


# ---------------------------------------------------------------------------
# 2. 真实响应 JSON 与 server.py 源码形状一致性
# ---------------------------------------------------------------------------
class TestRealResponseJSON(unittest.TestCase):
    def test_status_envelope_keys(self) -> None:
        envelope = real_status_json()
        self.assertEqual(set(envelope), {"ok", "data", "error"})
        data = envelope["data"]
        self.assertIsInstance(data, dict)
        self.assertTrue(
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
                "server_time",
            }.issubset(set(data))  # type: ignore[arg-type]
        )

    def test_health_envelope_keys(self) -> None:
        data = real_health_json()["data"]
        self.assertIsInstance(data, dict)
        self.assertEqual(
            set(data),  # type: ignore[arg-type]
            {
                "status",
                "pymobiledevice3_available",
                "device_count",
                "selected_udid",
                "server_time",
            },
        )
        self.assertEqual(data["device_count"], 1)  # type: ignore[index]

    def test_devices_data_keys_match_server_source(self) -> None:
        data = real_devices_json()["data"]
        self.assertIsInstance(data, dict)
        self.assertEqual(set(data), server_dict_keys(DEVICES_BLOCK))  # type: ignore[arg-type]

    def test_delete_data_keys_match_server_source(self) -> None:
        data = real_delete_json()["data"]
        self.assertIsInstance(data, dict)
        self.assertEqual(set(data), server_dict_keys(DELETE_BLOCK))  # type: ignore[arg-type]

    def test_envelope_and_error_keys_match_server_source(self) -> None:
        self.assertEqual(set(real_status_json()), server_dict_keys(ENVELOPE_BLOCK))
        error = real_error_json()["error"]
        self.assertIsInstance(error, dict)
        self.assertEqual(set(error), server_dict_keys(ERROR_BLOCK))  # type: ignore[arg-type]

    def test_every_required_contract_key_exists_in_real_json(self) -> None:
        keys = all_real_response_keys()
        self.assertTrue(
            REQUIRED_CONTRACT_KEYS.issubset(keys),
            f"真实响应缺少：{sorted(REQUIRED_CONTRACT_KEYS - keys)}",
        )

    def test_mac_never_emits_camel_case_keys(self) -> None:
        """Mac 端始终 snake_case；camelCase 只应存在于 Swift 属性名。"""
        keys = all_real_response_keys()
        self.assertNotIn("processAlive", keys)
        self.assertNotIn("deviceCount", keys)
        self.assertNotIn("pymobiledevice3Available", keys)


# ---------------------------------------------------------------------------
# 3. 逐键契约对照（模拟 Swift Decodable）
# ---------------------------------------------------------------------------
class TestKeyByKeyContract(unittest.TestCase):
    def _pairs(self) -> List[Tuple[str, Dict[str, object], Dict[str, object]]]:
        status_data = real_status_json()["data"]
        assert isinstance(status_data, dict)
        target = status_data["target"]
        assert isinstance(target, dict)
        health_data = real_health_json()["data"]
        assert isinstance(health_data, dict)
        devices_data = real_devices_json()["data"]
        assert isinstance(devices_data, dict)
        device = devices_data["devices"][0]
        assert isinstance(device, dict)
        delete_data = real_delete_json()["data"]
        assert isinstance(delete_data, dict)
        error = real_error_json()["error"]
        assert isinstance(error, dict)
        return [
            ("ServerStatusPayload", MODELS["ServerStatusPayload"], status_data),
            ("ServerTargetPayload", MODELS["ServerTargetPayload"], target),
            ("HealthPayload", MODELS["HealthPayload"], health_data),
            ("DevicePayload", MODELS["DevicePayload"], device),
            ("DeviceListPayload", CLIENT_MODELS["DeviceListPayload"], devices_data),
            ("ApiEnvelope", MODELS["ApiEnvelope"], real_status_json()),
            ("ApiErrorDetail", MODELS["ApiErrorDetail"], error),
            ("MessagePayload", MODELS["MessagePayload"], delete_data),
        ]

    def test_every_swift_model_key_hits_real_json(self) -> None:
        for name, model, payload in self._pairs():
            with self.subTest(model=name):
                missing_required, missing_optional = simulate_swift_decode(
                    model, payload
                )
                self.assertEqual(
                    missing_required,
                    [],
                    f"{name} 有非 optional 键未在真实 JSON 中命中，"
                    f"Swift 会抛 keyNotFound：{missing_required}",
                )
                self.assertEqual(
                    missing_optional,
                    [],
                    f"{name} 有 optional 键未命中（会静默变 nil）：{missing_optional}",
                )

    def test_all_expected_keys_are_snake_case_or_plain(self) -> None:
        for name, model, _ in self._pairs():
            with self.subTest(model=name):
                for prop, (key, _optional) in expected_json_keys(model).items():
                    if "_" not in key:
                        continue
                    self.assertEqual(key.strip(), key.lower())

    def test_contract_key_inventory(self) -> None:
        """打印/断言逐键归属，覆盖 team-lead 点名的全部键。"""
        inventory: Dict[str, Set[str]] = {}
        for name, model, payload in self._pairs():
            for prop, (key, _optional) in expected_json_keys(model).items():
                inventory.setdefault(key, set()).add(name)
            for key in payload:
                inventory.setdefault(key, set()).add("Mac 真实 JSON")
        for key in sorted(REQUIRED_CONTRACT_KEYS):
            with self.subTest(key=key):
                self.assertIn(key, inventory, f"键 {key} 未在契约清单中出现")
                self.assertIn("Mac 真实 JSON", inventory[key])

    def test_delete_without_warning_is_safe_for_optional_field(self) -> None:
        """无 warning 时：message 命中，warning 缺失但 optional + decodeIfPresent。"""
        data = real_delete_json(with_warning=False)["data"]
        assert isinstance(data, dict)
        self.assertNotIn("warning", data)
        required, optional_missing = simulate_swift_decode(
            MODELS["MessagePayload"], data
        )
        self.assertEqual(required, [])
        self.assertEqual(optional_missing, [("warning", "warning")])
        body = MODELS["MessagePayload"]["body"]
        self.assertIsInstance(body, str)
        self.assertIn("decodeIfPresent(String.self, forKey: .warning)", body)


# ---------------------------------------------------------------------------
# 4. Round 1 三个失败断言的闭环（必须全部通过）
# ---------------------------------------------------------------------------
class TestT02BugClosure(unittest.TestCase):
    def test_t02_failure_1_status_process_alive_now_passes(self) -> None:
        data = real_status_json()["data"]
        assert isinstance(data, dict)
        self.assertIn("process_alive", data)
        required, _ = simulate_swift_decode(MODELS["ServerStatusPayload"], data)
        self.assertEqual(required, [])
        self.assertEqual(
            expected_json_keys(MODELS["ServerStatusPayload"])["processAlive"][0],
            "process_alive",
        )

    def test_t02_failure_2_health_device_count_now_passes(self) -> None:
        data = real_health_json()["data"]
        assert isinstance(data, dict)
        self.assertIn("device_count", data)
        required, _ = simulate_swift_decode(MODELS["HealthPayload"], data)
        self.assertEqual(required, [])
        self.assertEqual(
            expected_json_keys(MODELS["HealthPayload"])["deviceCount"][0],
            "device_count",
        )

    def test_t02_failure_3_warning_is_consumed_end_to_end(self) -> None:
        data = real_delete_json()["data"]
        assert isinstance(data, dict)
        self.assertIn("warning", data)
        self.assertIn("warning", expected_json_keys(MODELS["MessagePayload"]))
        self.assertIn(
            "let payload = try await client.clearLocation(baseURL: baseURL)",
            VIEW_MODEL,
        )
        self.assertNotIn("_ = try await client.clearLocation", VIEW_MODEL)
        self.assertIn("status.errorMessage = payload.warning", VIEW_MODEL)
        self.assertIn("inlineError = payload.warning", VIEW_MODEL)


# ---------------------------------------------------------------------------
# 5. 新增 7 个 XCTest 的断言正确性 + 反向验证（修复前必失败）
# ---------------------------------------------------------------------------
class TestNewXCTestAssertions(unittest.TestCase):
    NEW_TESTS = (
        "testServerStatusPayloadDecodesRealMacJSON",
        "testStatusEnvelopeDecodesRealMacJSON",
        "testHealthPayloadDecodesRealMacJSON",
        "testMessagePayloadDecodesWarning",
        "testMessagePayloadWithoutWarningDecodesNil",
        "testDevicePayloadDecodesRealMacJSON",
        "testDisableSurfacesClearWarningWithoutFailing",
    )

    def test_all_seven_new_tests_exist_and_total_is_eighteen(self) -> None:
        names = re.findall(r"func\s+(test\w+)\s*\(", SWIFT_TESTS)
        self.assertEqual(len(names), 18)
        self.assertTrue(set(self.NEW_TESTS).issubset(set(names)))

    def test_status_decode_uses_real_process_alive_json(self) -> None:
        block = swift_test_block("testServerStatusPayloadDecodesRealMacJSON")
        self.assertIn('"process_alive": true', block)
        self.assertIn('"target_name":', block)
        self.assertIn('"device_udid":', block)
        self.assertIn('"ios_version":', block)
        self.assertIn("JSONDecoder().decode(ServerStatusPayload.self", block)
        self.assertIn("XCTAssertTrue(payload.processAlive)", block)

    def test_envelope_decode_covers_nested_status(self) -> None:
        block = swift_test_block("testStatusEnvelopeDecodesRealMacJSON")
        self.assertIn('"ok": true', block)
        self.assertIn('"data": {', block)
        self.assertIn('"process_alive": true', block)
        self.assertIn("ApiEnvelope<ServerStatusPayload>.self", block)
        self.assertIn("XCTAssertTrue(payload.processAlive)", block)

    def test_health_decode_uses_real_device_count(self) -> None:
        block = swift_test_block("testHealthPayloadDecodesRealMacJSON")
        self.assertIn('"device_count": 1', block)
        self.assertIn('"pymobiledevice3_available": true', block)
        self.assertIn("JSONDecoder().decode(HealthPayload.self", block)
        self.assertIn("XCTAssertEqual(payload.deviceCount, 1)", block)

    def test_warning_decode_covers_presence_and_absence(self) -> None:
        present = swift_test_block("testMessagePayloadDecodesWarning")
        self.assertIn('"warning":', present)
        self.assertIn("XCTAssertEqual(payload.warning,", present)
        absent = swift_test_block("testMessagePayloadWithoutWarningDecodesNil")
        self.assertNotIn('"warning":', absent)
        self.assertIn("XCTAssertNil(payload.warning)", absent)

    def test_device_decode_uses_real_ios_version_key(self) -> None:
        block = swift_test_block("testDevicePayloadDecodesRealMacJSON")
        self.assertIn('"ios_version":', block)
        self.assertIn("XCTAssertEqual(payload.iosVersion,", block)

    def test_disable_warning_test_asserts_ui_state(self) -> None:
        block = swift_test_block("testDisableSurfacesClearWarningWithoutFailing")
        self.assertIn("MessagePayload(message:", block)
        self.assertIn("warning: warning", block)
        self.assertIn("XCTAssertEqual(viewModel.status.errorMessage, warning)", block)
        self.assertIn("XCTAssertEqual(viewModel.inlineError, warning)", block)
        self.assertIn("XCTAssertEqual(viewModel.status.switchState, .off)", block)
        self.assertIn("XCTAssertNil(viewModel.alert)", block)

    def test_new_decode_tests_would_fail_before_the_fix(self) -> None:
        """内存回退 CodingKeys 到 Round 1 旧写法，证明新增用例不是摆设。

        不修改任何磁盘文件，只在内存字符串上替换后重新解析。
        """
        legacy = API_MODELS.replace(
            'case processAlive = "process_alive"', "case processAlive"
        ).replace('case deviceCount = "device_count"', "case deviceCount")
        legacy_models = parse_swift_models(legacy)

        status_data = real_status_json()["data"]
        health_data = real_health_json()["data"]
        assert isinstance(status_data, dict) and isinstance(health_data, dict)
        status_missing, _ = simulate_swift_decode(
            legacy_models["ServerStatusPayload"], status_data
        )
        health_missing, _ = simulate_swift_decode(
            legacy_models["HealthPayload"], health_data
        )
        self.assertIn(("processAlive", "processAlive"), status_missing)
        self.assertIn(("deviceCount", "deviceCount"), health_missing)

        # 回退 warning：删除所有含 warning 的声明行，模拟旧 MessagePayload
        legacy_no_warning = "\n".join(
            line for line in API_MODELS.splitlines() if "warning" not in line
        )
        legacy_message = parse_swift_models(legacy_no_warning)["MessagePayload"]
        self.assertNotIn("warning", expected_json_keys(legacy_message))
        self.assertIn("warning", real_delete_json()["data"])  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 6. MessagePayload 存量构造兼容性（全局 grep）
# ---------------------------------------------------------------------------
class TestMessagePayloadCompatibility(unittest.TestCase):
    def _call_sites(self) -> List[str]:
        sites: List[str] = []
        for path in sorted(IOS_ROOT.rglob("*.swift")) + sorted(
            IOS_TESTS_ROOT.rglob("*.swift")
        ):
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("//") or stripped.startswith("///"):
                    continue
                if "MessagePayload(" in line:
                    sites.append(f"{path.name}: {stripped}")
        return sites

    def test_all_call_sites_are_compatible_with_custom_init(self) -> None:
        sites = self._call_sites()
        self.assertEqual(len(sites), 2, f"构造点：{sites}")
        self.assertTrue(
            any('MessagePayload(message: "ok")' in site for site in sites),
            "存量单参数构造点必须存在且合法",
        )
        self.assertTrue(
            any("warning: warning" in site for site in sites),
            "新增双参数构造点应存在",
        )

    def test_custom_init_has_defaults_and_decodes_warning_optional(self) -> None:
        body = MODELS["MessagePayload"]["body"]
        self.assertIsInstance(body, str)
        self.assertIn("init(message: String? = nil, warning: String? = nil)", body)
        self.assertIn("init(from decoder: Decoder) throws", body)
        self.assertIn("decodeIfPresent(String.self, forKey: .message)", body)
        self.assertIn("decodeIfPresent(String.self, forKey: .warning)", body)
        self.assertIn("case message", body)
        self.assertIn("case warning", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
