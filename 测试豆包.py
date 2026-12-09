"""Prepare reproducible image inputs and call the official Ark endpoint."""

import argparse
import base64
import csv
import difflib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
CASES = PROJECT / "案例原始材料-20261122"
SKILL_ZIP = PROJECT.parent / "项目理解/服务板块AI搭建/原始记录/SKILL-v10-按修改后话术优化.zip"
PREPARED = ROOT / "首轮输入"
MODEL = "doubao-seed-2-1-lite-260915"
ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
DOC = "https://www.volcengine.com/docs/82379/1330310"
PARTS = ["SKILL.md", "references/dimensions.md", "references/elements.md", "references/style-guide.md"]
CASE_IDS = ["C01", "C05", "C08"]
TZ = timezone(timedelta(hours=8))
REQUEST_TEXT = (
    "点评模式：入门\n案例编号：{case_id}\n"
    "附件仅包含一张学员作业。请根据已提供的刀画点评Skill，给学员生成点评。\n"
    "只根据本图可见事实判断。看不清或没有充分依据的问题，不要硬提。\n"
    "如有值得改进的问题，优先选择最重要的一处，说明具体位置、可见现象、"
    "一个正确且简单的调整动作及预期变化。\n"
    "图中如有纯灰色矩形，是署名脱敏遮挡，不属于作品，忽略遮挡区域及其边界。\n"
    "不要输出分析过程、案例编号、评分或测试说明。"
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def candidate_main(text):
    replacements = {
        '**任何一条"没做到"，它就是本次点评的改进点**，不要绕开它去挑局部小毛病。':
        '**透视检查只产生候选问题，不自动成为本次改进点。**先确认它在本图有清晰证据，再和其他候选比较实际影响；没有问题的项目直接跳过，不能把风格差异或看不清当作透视错误。',
        '**扫结构、挑主问题**：透视过关了，再看构图与比例、整体色调与黑白灰；这些立得住，才往形体（元素形态走向）和技法细节（细碎、密实、生硬、反光）里找。**挑出的主问题必须过第五节的"核心点三筛"，任何一筛不过就重选。**':
        '**比较候选、挑主问题**：综合透视、构图比例、色调明暗、形体走向与技法现象，先删除没有明确位置和可见证据的候选，再按对本幅画面的影响程度排序。只保留最有把握且最值得调整的一处，不因类别或检查顺序提前定主问题。**仍须通过第五节的核心点三筛。**',
        '## 五、挑点优先级（决定点评有没有价值）':
        '## 五、挑点比较（类别用于盘点，主问题按本图证据和影响选择）',
        '| 一、结构层（最要紧） |': '| 结构候选 |',
        '决定画面立不立得住。**第一主问题优先从这里选**':
        '检查它是否确实影响本图的大关系；不能仅因为属于结构层就优先选它',
        '| 二、形体层 |': '| 形体候选 |',
        '| 三、技法层（最次） |': '| 技法候选 |',
        '局部小瑕疵。作为唯一主问题时，前两层没问题才提；作为进阶模式的第二个问题，也必须确有改进价值，不能凑数':
        '若某处技法问题证据最清楚、实际影响最大，也可以作为首要问题；不能为寻找结构问题而忽略它。进阶模式第二个问题仍须独立且值得改，不能凑数',
    }
    result = text
    for before, after in replacements.items():
        if result.count(before) != 1:
            raise RuntimeError("候选规则与原版不匹配，已停止，避免改错位置。")
        result = result.replace(before, after, 1)
    return result


def prepare(variant="baseline"):
    PREPARED.mkdir(parents=True, exist_ok=True)
    source = json.loads((CASES / "提取索引.json").read_text(encoding="utf-8-sig"))
    case_map = {item["id"]: item for item in source["cases"]}
    parts = []
    part_hashes = {}
    variant_directory = {"baseline": "原版v10", "candidate": "候选版-仅调整选点", "compact": "精简版-原v10主文件"}[variant]
    selected_parts = ["SKILL.md"] if variant == "compact" else PARTS
    with zipfile.ZipFile(SKILL_ZIP) as archive:
        for name in selected_parts:
            content = archive.read(name)
            if variant == "candidate" and name == "SKILL.md":
                original_text = content.decode("utf-8-sig")
                changed_text = candidate_main(original_text)
                content = changed_text.encode("utf-8")
                diff = "".join(difflib.unified_diff(original_text.splitlines(True), changed_text.splitlines(True),
                                                 fromfile="v10/SKILL.md", tofile="candidate/SKILL.md"))
                (PREPARED / "候选版改动.diff").write_text(diff, encoding="utf-8")
            part_hashes[name] = digest(content)
            output = PREPARED / variant_directory / name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(content)
            parts.append(f"\n\n===== {name} =====\n\n" + content.decode("utf-8-sig"))
    preface = "\n以下为完整刀画点评Skill及其引用材料。\n"
    if variant == "compact":
        preface = "\n本次仅提供原版v10的SKILL.md主文件。未附带references目录，这些文件不可访问，不要假装读取。请依据实际提供的内容和图片点评。\n"
    system = preface + "".join(parts)
    system_name = {"baseline": "完整系统提示.txt", "candidate": "候选版完整系统提示.txt", "compact": "精简版完整系统提示.txt"}[variant]
    (PREPARED / system_name).write_text(system, encoding="utf-8")
    image_records = {}
    for case_id in CASE_IDS:
        original = CASES / case_map[case_id]["student_image"]["path"]
        target = PREPARED / "仅上传这些作业图" / (case_id + ".png")
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(original) as original_image:
            image = original_image.convert("RGB")
            if case_id == "C01":
                assert image.size == (1125, 859)
                ImageDraw.Draw(image).rectangle((0, 798, 209, 858), fill=(180, 180, 180))
                operation = {"kind": "mask", "box_inclusive": [0, 798, 209, 858], "purpose": "去除左下署名"}
            elif case_id == "C08":
                assert image.size == (1028, 814)
                image = image.crop((0, 0, 1028, 756))
                operation = {"kind": "crop", "box": [0, 0, 1028, 756], "purpose": "裁去底部署名文字边框"}
            else:
                operation = {"kind": "none"}
            image.save(target)
            image_records[case_id] = {
                "path": str(target), "source_sha256": digest(original.read_bytes()),
                "sha256": digest(target.read_bytes()), "size": list(image.size), "preprocessing": operation,
            }
        (PREPARED / (case_id + "-请求.txt")).write_text(REQUEST_TEXT.format(case_id=case_id), encoding="utf-8")
    metadata = {
        "model": MODEL, "variant": variant, "endpoint": ENDPOINT, "model_source": DOC,
        "model_documentation_checked": "2026-11-22", "account_access": "2026-11-22已成功调用",
        "skill_parts": part_hashes, "system_sha256": digest(system.encode("utf-8")),
        "system_utf8_bytes": len(system.encode("utf-8")), "images": image_records,
        "params": {"max_tokens": 1536, "thinking": {"type": "disabled"}},
        "limitations": [("仅保留原版v10主文件，未附带三份引用材料，可能缺少必要技法信息" if variant == "compact"
                          else "本轮系统提示由完整v10与全部引用材料拼接，不保证与负责人旧工作台完全一致"),
                        "测试图来源于原Excel内嵌版本，并非已确认相机原文件", "人工反馈未进入本轮用户请求"],
    }
    metadata_name = {"baseline": "输入与版本记录.json", "candidate": "候选版输入与版本记录.json", "compact": "精简版输入与版本记录.json"}[variant]
    write_json(PREPARED / metadata_name, metadata)
    return system, image_records, metadata


def load_key():
    for name in ("ARK_API_KEY", "DOUBAO_API_KEY", "VOLCENGINE_ARK_API_KEY"):
        if os.environ.get(name, "").strip():
            return os.environ[name].strip()
    command = (
        "$ErrorActionPreference='Stop';"
        "$p=Join-Path $env:LOCALAPPDATA 'CodexProjectCredentials\\daohua-doubao\\ark-key.xml';"
        "$c=Import-Clixml -LiteralPath $p;"
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
        "[Console]::Write($c.GetNetworkCredential().Password)"
    )
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True,
                            timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or not result.stdout.strip():
        raise RuntimeError("未找到可读取的本机豆包密钥，请在本机密钥窗口保存。")
    return result.stdout.decode("utf-8").strip()


def payload_for(case_id, system, images, request_text=None, params=None):
    data = Path(images[case_id]["path"]).read_bytes()
    return {
        "model": MODEL, **(params if params is not None else {"max_tokens": 1536, "thinking": {"type": "disabled"}}),
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": [
                         {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(data).decode("ascii")}},
                         {"type": "text", "text": request_text if request_text is not None else REQUEST_TEXT.format(case_id=case_id)}]}],
    }


def redact(value, key):
    return json.loads(json.dumps(value, ensure_ascii=False).replace(key, "[REDACTED]"))


def windows_https(payload, key, timeout_seconds=180):
    # Send headers through stdin so the credential never appears in argv or files.
    if any(character.isspace() for character in key):
        raise RuntimeError("本机密钥含空白字符，请重新配置。")
    with tempfile.TemporaryDirectory(prefix="doubao-request-") as directory:
        request_path = Path(directory) / "request.json"
        response_path = Path(directory) / "response.json"
        headers_path = Path(directory) / "response-headers.txt"
        request_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        command = ["curl.exe", "--silent", "--show-error", "--http1.1", "--tlsv1.2", "--max-time", str(timeout_seconds),
                   "--header", "@-", "--header", "Expect:", "--data-binary", "@" + str(request_path),
                   "--dump-header", str(headers_path), "--output", str(response_path),
                   "--write-out", "%{http_code}", ENDPOINT]
        result = subprocess.run(command, input=("Authorization: Bearer " + key + "\nContent-Type: application/json\n").encode("utf-8"),
                                capture_output=True, timeout=timeout_seconds + 20, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError("HTTPS 传输失败：" + result.stderr.decode("utf-8", errors="replace").replace(key, "[REDACTED]")[:1500])
        request_id = None
        for line in headers_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("x-request-id:"):
                request_id = line.split(":", 1)[1].strip()
        return {"status": int(result.stdout.decode("ascii").strip()),
                "body": response_path.read_text(encoding="utf-8"), "request_id": request_id}


def call_once(case_id, round_number, system, images, metadata, key, output, request_text=None):
    user_text = request_text if request_text is not None else REQUEST_TEXT.format(case_id=case_id)
    request_payload = payload_for(case_id, system, images, user_text, metadata["params"])
    attempt_id = f"{case_id}-R{round_number}"
    record = {"attempt": attempt_id, "case": case_id, "round": round_number, "requested_model": MODEL,
              "start_time": datetime.now(TZ).isoformat(), "system_sha256": metadata["system_sha256"],
              "image_sha256": images[case_id]["sha256"], "user_text": user_text,
              "variant": metadata.get("variant", "baseline"), "task": metadata.get("task", "critique"),
              "params": metadata["params"], "success": False, "quality_verdict": "待核对",
              "automatic_retries": 0, "actual_fee": None, "transport": "Windows curl HTTPS"}
    started = time.perf_counter()
    try:
        response = windows_https(request_payload, key)
        record["http_status"] = response.get("status")
        record["request_id"] = response.get("request_id")
        if response.get("status") != 200:
            raise RuntimeError(response.get("transport_error") or response.get("body") or "接口未返回成功状态。")
        decoded = json.loads(response["body"])
        record["response"] = redact(decoded, key)
        record["returned_model"] = decoded.get("model")
        record["usage"] = decoded.get("usage", {})
        choice = decoded.get("choices", [{}])[0]
        content = choice.get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "\n".join(item.get("text", "") for item in content if isinstance(item, dict))
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("接口未返回非空点评正文。")
        record["review"] = content.replace(key, "[REDACTED]")
        record["finish_reason"] = choice.get("finish_reason")
        record["success"] = record["finish_reason"] != "length"
        if not record["success"]:
            record["error"] = "输出达到上限，记为截断，不作为完整成功点评。"
    except Exception as error:
        record["error"] = str(error).replace(key, "[REDACTED]")
    record["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    write_json(output / (attempt_id + ".json"), redact(record, key))
    if record.get("review"):
        (output / (attempt_id + "-点评.txt")).write_text(record["review"], encoding="utf-8-sig")
    return record


def summary(output, records):
    with (output / "测试记录.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["案例", "轮次", "请求模型", "返回模型", "调用成功", "耗时秒", "输入token", "输出token",
                         "实际费用", "点评原文", "错误信息", "已知错误是否重现", "动作专业性", "结论"])
        for record in records:
            usage = record.get("usage", {})
            writer.writerow([record["case"], record["round"], MODEL, record.get("returned_model", ""), record["success"],
                             record["elapsed_seconds"], usage.get("prompt_tokens", ""), usage.get("completion_tokens", ""),
                             "", record.get("review", ""), record.get("error", ""), "待核对", "待核验", "待核对"])
    write_json(output / "运行状态.json", {"attempts": len(records), "successes": sum(r["success"] for r in records),
                                         "quality_evaluated": False, "fees_verified": False, "output": str(output)})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["prepare", "smoke", "baseline"], default="prepare")
    parser.add_argument("--variant", choices=["baseline", "candidate", "compact"], default="baseline")
    parser.add_argument("--rounds", choices=[1, 2], type=int, default=2)
    args = parser.parse_args()
    system, images, metadata = prepare(args.variant)
    # Check that only a student image and the fixed request enter the user message.
    for case_id in CASE_IDS:
        payload = payload_for(case_id, system, images)
        assert len(payload["messages"]) == 2
        assert [part["type"] for part in payload["messages"][1]["content"]] == ["image_url", "text"]
        assert len(base64.b64decode(payload["messages"][1]["content"][0]["image_url"]["url"].split(",", 1)[1])) > 1000
    if args.mode == "prepare":
        print(json.dumps({"prepared": True, "cases": CASE_IDS, "system_bytes": metadata["system_utf8_bytes"]}))
        return 0
    key = load_key()
    stamp = datetime.now(TZ).strftime("%Y%m%d-%H%M%S-%f")
    output = ROOT / "测试结果" / (stamp + "-" + args.mode + "-" + args.variant)
    output.mkdir(parents=True)
    write_json(output / "输入与版本记录.json", metadata)
    (output / "完整系统提示.txt").write_text(system, encoding="utf-8")
    records = []
    schedule = [("C01", 1)] if args.mode == "smoke" else [(c, r) for r in range(1, args.rounds + 1) for c in CASE_IDS]
    for case_id, round_number in schedule:
        known_tokens = 0
        for attempt_path in (ROOT / "测试结果").glob("*/C??-R?.json"):
            saved_attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
            known_tokens += saved_attempt.get("usage", {}).get("total_tokens", 0)
        if known_tokens + 45000 > 450000:
            print("达到本轮保守用量上限，已停止，不继续扩大测试。", flush=True)
            return 1
        record = call_once(case_id, round_number, system, images, metadata, key, output)
        records.append(record)
        summary(output, records)
        print(json.dumps({"case": case_id, "round": round_number, "success": record["success"],
                          "http_status": record.get("http_status"), "elapsed_seconds": record["elapsed_seconds"],
                          "usage": record.get("usage", {}), "output": str(output)}, ensure_ascii=False), flush=True)
        if not record["success"]:
            print("已记录失败并停止，未自动重试或切换模型。", flush=True)
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"未开始或无法继续：{type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(2)
