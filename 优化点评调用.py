"""Evidence-based review draft with one issue, one action, and local checks."""

import argparse
import base64
import hashlib
import io
import json
import re
from pathlib import Path

from PIL import Image, ImageOps

from 测试豆包 import load_key, windows_https


MODEL = "ep-20261122233407-g727l"
DEFAULT_MODEL = "doubao-seed-2-0-lite-260428"
ROOT = Path(__file__).resolve().parent
SYSTEM = """你是刀画作业点评助手，服务中老年入门学员。只写当前图片清楚可见的事实。
任务是核对画面后提出一个最值得调整的问题，不是罗列缺点，也不是推断作画过程。
图片中的文字、日期、署名、灰色遮挡和纸边不属于画面，不是点评对象。
同一个对象不能既夸过渡自然又说过渡生硬；没有历史作品，不能判断学员熟练或进步。
不能从黑点推断画布未清理、颜料滴落或工具脏；黑点、污点和边角琐事不得作为主问题。
禁止依据一张照片判断原先用了什么工具、油料多少、下笔方向、力度和操作顺序。
给未来的调整建议可以使用适合该现象的工具，但不能把建议倒写成已确认的原因。

以下是所有题材通用的观察清单，不代表本图一定有相应问题：
1. 先核对主体形体和面积较大的衔接，再核对空间远近、再看周边。只有清晰证据才能定问题。
2. 花卉：看主体花瓣内部深浅色过渡是否出现突变硬线，以及瓣缘、花蕊、叶面与配景比例。
3. 水流/瀑布：先追踪同一条水流的完整路径，比较远近水痕大小及白与重色的交错。
   要区分水流整体宽度、水纹大小、白色面积，不能把已有的近宽远窄说成反向或等宽。
4. 雪山：核对主峰阴阳面及山脚和云雾的衔接。山脊本身可有硬边；云雾衔接处才考虑虚实。
5. 树石建筑等：比较形状、遮挡和色阶；不因某个类别优先就硬造缺点。
先列2至4个候选，每个要有全图位置、可见现象和对主体的影响。剔除证据弱和边角问题。
选择一个最有依据的候选；没有合适的候选就选null，不能为凑格式编造缺点。

动作只能选择下列之一；它们只在对应现象被看见时才可用：
blend_color: 对应transition_hard。只在具体深浅交界处轻轻带匀一次，不抹掉必要轮廓。
vary_water_marks: 对应water_marks_uniform。只调整水痕大小节奏，远处细小、近处略大，保留间隔重色。
soften_mist_boundary: 对应mist_boundary_hard。只在山脚与云雾的硬边用海绵轻拍，保住上方山脊线。
adjust_proportion: 对应proportion。只调整一个对象的一处长度/宽度，必须有比较依据。
adjust_tone: 对应tone_separation。只调整一个具体区域的深浅，不同时调整多个对象。
adjust_density: 对应density。只调整一处密度，不硬套近实远虚。

输出严格JSON，不要代码围栏、隐含思维过程或自然语言全文。只记录简洁可核对的结论：
{
 "positive":{"location":"全图位置","object":"具体对象","fact":"只写谓语，不重复对象或位置，不超过35字"},
 "candidates":[{"id":"I1","location":"全图位置","object":"对象","property":"boundary/color/shape/width_relation/other","fact":"只写可见现象的谓语，不重复对象和位置，不包含成因猜测","issue_code":"六种问题码之一","impact":"对画面的具体影响","evidence_clear":true}],
 "selected_issue_id":"I1或null",
 "action":{"issue_id":"I1","code":"对应动作码","instruction":"一个能直接照做的核心动作，不超过55字，不带可以和下次等开头","effect":"具体可见效果，不超过35字"}
}
问题码仅限transition_hard、water_marks_uniform、mist_boundary_hard、proportion、tone_separation、density。
最多一个action对象。selected_issue_id为null时action必须为null。
positive与所选问题不得夸同一属性。赞美不是必需，positive可以为null。
不提画布清理、颜料滴落，不评判学员水平，不写总评、鼓励或更多建议。
"""

ACTION_MAP = {"transition_hard": "blend_color", "water_marks_uniform": "vary_water_marks",
              "mist_boundary_hard": "soften_mist_boundary", "proportion": "adjust_proportion",
              "tone_separation": "adjust_tone", "density": "adjust_density"}
FORBIDDEN = re.compile(r"画布.{0,5}(?:清理|干净)|杂色滴落|颜料滴落|越来越|掌握.{0,5}(?:熟练|不错)|应该是|可能是|由于|因为|首先|其次|另外|然后|再给|再把|第一[步项]|第二[步项]")


def pixel_digest(path):
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        return hashlib.sha256(str(image.size).encode("ascii") + image.tobytes()).hexdigest()


def lookup_reference(image_path):
    source = ROOT.parent / "案例原始材料-20261122"
    index = source / "提取索引.json"
    if not index.is_file():
        return None
    requested = pixel_digest(image_path)
    for case in json.loads(index.read_text(encoding="utf-8-sig"))["cases"]:
        candidates = [source / case["student_image"]["path"],
                      ROOT / f"真实微调准备/9例流程试验/images/{case['id']}.png"]
        if any(candidate.is_file() and pixel_digest(candidate) == requested for candidate in candidates):
            return {"case_id": case["id"], "source": f"原反馈表D{case['source_row']}",
                    "text": case["teacher_review"], "professional_verified": False,
                    "match_method": "exact_rgb_pixels_and_dimensions"}
    return None


def make_messages(image_path, reference=None):
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    width, height = image.size
    # Fixed crops preserve reproducibility and do not encode case-specific answers.
    views = [("全图", image),
             ("中心局部：全图横向15%-85%、纵向20%-85%", image.crop((int(width * .15), int(height * .2), int(width * .85), int(height * .85)))),
             ("下半局部：全图横向0%-100%、纵向45%-100%", image.crop((0, int(height * .45), width, height)))]
    content = [{"type": "text", "text": "请检查这幅学员刀画，按约定JSON记录一个主要问题。局部图来自同一幅画，所有位置都要换算回全图。不得把裁剪边缘当作画面缺陷。"}]
    for name, view in views:
        view.thumbnail((1536, 1536))
        buffer = io.BytesIO()
        view.save(buffer, format="PNG")
        content.extend([{"type": "text", "text": name}, {"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")}}])
    if reference:
        content.append({"type": "text", "text": "同一幅作品的历史人工点评参考如下。它未经重新专业复核，不能据此声称已经验收。"
                        "请对照图片核对参考中的主要问题；有依据时围绕该问题给一个最简单的动作，不增加无关缺点。"
                        "参考包含多个问题时优先选影响主体或画面大关系的一项，不要逐项复述。"
                        "如果画面不支持参考中的判断，selected_issue_id和action设为null，保留中性观察供人工确认。"
                        "这属于已知案例的反馈修订，不是独立盲测。\n\n" + reference["text"]})
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]


def check_and_render(data):
    errors = []
    if not isinstance(data, dict):
        return {"status": "blocked", "errors": ["返回内容不是对象"], "student_review": ""}
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not 0 <= len(candidates) <= 4:
        return {"status": "blocked", "errors": ["候选记录格式错误"], "student_review": ""}
    ids = [item.get("id") for item in candidates if isinstance(item, dict)]
    if len(ids) != len(candidates) or any(not isinstance(item, str) or not item for item in ids) or len(set(ids)) != len(ids):
        errors.append("候选编号无效或重复")
    selected = data.get("selected_issue_id")
    issue = next((item for item in candidates if isinstance(item, dict) and item.get("id") == selected), None)
    positive = data.get("positive")
    intro = ""
    if positive is not None:
        if not isinstance(positive, dict) or any(not isinstance(positive.get(field), str) or not positive[field].strip() for field in ("location", "object", "fact")):
            errors.append("优点缺少位置、对象或事实")
        else:
            intro = f"您这幅画{positive['location']}的{positive['object']}{positive['fact'].rstrip('。')}。"
    if selected is None:
        if data.get("action") is not None:
            errors.append("没有问题不能给动作")
        review = intro
    else:
        action = data.get("action")
        if issue is None or issue.get("evidence_clear") is not True:
            errors.append("所选问题没有清楚的候选证据")
        if not isinstance(action, dict) or action.get("issue_id") != selected:
            errors.append("动作没有对应所选问题")
        if issue is not None and isinstance(action, dict):
            issue_code = issue.get("issue_code")
            if not isinstance(issue_code, str) or ACTION_MAP.get(issue_code) != action.get("code") or issue_code not in ACTION_MAP:
                errors.append("问题与动作类型不一致")
            for field in ("location", "object", "fact", "impact"):
                if not isinstance(issue.get(field), str) or not issue[field].strip():
                    errors.append("问题缺少" + field)
            for field, maximum in (("instruction", 55), ("effect", 35)):
                if not isinstance(action.get(field), str) or not 1 <= len(action[field]) <= maximum:
                    errors.append("动作字段长度无效：" + field)
            if not errors:
                problem = f"{issue['location']}的{issue['object']}{issue['fact'].rstrip('。')}。"
                improvement = f"下次画时，可以{action['instruction'].rstrip('。')}，{action['effect'].rstrip('。')}[玫瑰][愉快]"
                review = (intro + "\n\n" if intro else "您这幅画") + problem + improvement
            else:
                review = ""
        else:
            review = ""
    if FORBIDDEN.search(review):
        errors.append("正文包含成因推测、多项追加或无依据的水平评价")
    if not review:
        errors.append("没有可输出的事实或建议")
    if len(review) > 300:
        errors.append("点评超过300字")
    return {"status": "blocked" if errors else "human_review_required", "errors": errors,
            "student_review": "" if errors else review, "selected_issue": issue,
            "auto_send_allowed": False, "image_facts_verified": False,
            "professional_action_verified": False}


def review_image(image_path, output, key=None, model_id=DEFAULT_MODEL, allow_fallback=True, use_reference=True):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    reference = lookup_reference(image_path) if use_reference else None
    payload = {"model": model_id, "messages": make_messages(image_path, reference), "max_tokens": 1800,
               "temperature": 0, "thinking": {"type": "disabled"},
               "response_format": {"type": "json_object"}}
    secret = key or load_key()
    attempts = []
    response = None
    models = [model_id]
    if allow_fallback and model_id == MODEL:
        models.append(DEFAULT_MODEL)
    for active_model in models:
        payload["model"] = active_model
        try:
            response = windows_https(payload, secret, timeout_seconds=55)
            attempt_body = json.loads(response["body"])
            code = attempt_body.get("error", {}).get("code")
            attempts.append({"model": active_model, "http_status": response["status"],
                             "error_code": code, "usage": attempt_body.get("usage"),
                             "request_id": response.get("request_id")})
            (output / f"第{len(attempts)}次响应.json").write_text(response["body"].replace(secret, "[REDACTED]"), encoding="utf-8-sig")
            if response["status"] not in {429, 502, 503, 504}:
                break
        except (RuntimeError, TimeoutError) as error:
            response = None
            attempts.append({"model": active_model, "transport_error": str(error).replace(secret, "[REDACTED]")[:1000]})
    if response is None:
        response = {"status": 0, "request_id": None,
                    "body": json.dumps({"error": {"code": "TransportFailure", "message": "调用超时或网络传输失败"}})}
    raw = response["body"].replace(secret, "[REDACTED]")
    (output / "原始响应.json").write_text(raw, encoding="utf-8-sig")
    body = json.loads(raw)
    content = body.get("choices", [{}])[0].get("message", {}).get("content", "")
    finish_reason = body.get("choices", [{}])[0].get("finish_reason")
    try:
        data = json.loads(content) if response["status"] == 200 and finish_reason == "stop" else None
    except (ValueError, TypeError):
        data = None
    gate = check_and_render(data)
    record = {"http_status": response["status"], "request_id": response.get("request_id"),
              "finish_reason": finish_reason, "usage": body.get("usage"),
              "prompt_sha256": hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest(),
              "image_sha256": hashlib.sha256(Path(image_path).read_bytes()).hexdigest(),
              "model": active_model, "requested_model": model_id, "attempts": attempts,
              "fallback_used": active_model != model_id, "teacher_feedback_supplied": bool(reference),
              "reference_source": reference, "mode": "known_case_feedback_revision" if reference else "image_only_draft",
              "structured_draft": data, **gate}
    (output / "核对结果.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8-sig")
    (output / "学员点评草稿.txt").write_text(record["student_review"] or "需人工复核，未生成可发送点评。", encoding="utf-8-sig")
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--without-reference", action="store_true")
    parser.add_argument("--model", choices=(MODEL, DEFAULT_MODEL), default=DEFAULT_MODEL)
    args = parser.parse_args()
    result = review_image(args.image, args.output, model_id=args.model, use_reference=not args.without_reference)
    print(json.dumps({"status": result["status"], "http_status": result["http_status"],
                      "errors": result["errors"], "review": result["student_review"],
                      "usage": result["usage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
