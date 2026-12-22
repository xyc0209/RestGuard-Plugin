import os
import math
import re
import tempfile
import collections
import subprocess


def _get_ngrams(segment, max_order):
    """Extracts all n-grams upto a given maximum order from an input segment."""
    ngram_counts = collections.Counter()
    for order in range(1, max_order + 1):
        for i in range(0, len(segment) - order + 1):
            ngram = tuple(segment[i:i + order])
            ngram_counts[ngram] += 1
    return ngram_counts


# def compute_bleu(reference_corpus, translation_corpus, max_order=4, smooth=False):
#     """Computes BLEU score of translated segments against one or more references."""
#     matches_by_order = [0] * max_order
#     possible_matches_by_order = [0] * max_order
#     reference_length = 0
#     translation_length = 0
#     # if not reference_corpus or not translation_corpus:
#     #     print("Error: Reference or Translation corpus is empty.")
#     #     return 0, [], 0, 0, 0, 0  # Return a default value to avoid division by zero
#
#     for (references, translation) in zip(reference_corpus, translation_corpus):
#         reference_length += min(len(r) for r in references)
#         translation_length += len(translation)
#
#         merged_ref_ngram_counts = collections.Counter()
#         for reference in references:
#             merged_ref_ngram_counts |= _get_ngrams(reference, max_order)
#         translation_ngram_counts = _get_ngrams(translation, max_order)
#         overlap = translation_ngram_counts & merged_ref_ngram_counts
#         for ngram in overlap:
#             matches_by_order[len(ngram) - 1] += overlap[ngram]
#         for order in range(1, max_order + 1):
#             possible_matches = len(translation) - order + 1
#             if possible_matches > 0:
#                 possible_matches_by_order[order - 1] += possible_matches
#
#     precisions = [0] * max_order
#     for i in range(0, max_order):
#         if smooth:
#             precisions[i] = ((matches_by_order[i] + 1.) / (possible_matches_by_order[i] + 1.))
#         else:
#             if possible_matches_by_order[i] > 0:
#                 precisions[i] = (float(matches_by_order[i]) / possible_matches_by_order[i])
#             else:
#                 precisions[i] = 0.0
#
#     if min(precisions) > 0:
#         p_log_sum = sum((1. / max_order) * math.log(p) for p in precisions)
#         geo_mean = math.exp(p_log_sum)
#     else:
#         geo_mean = 0
#
#     ratio = float(translation_length) / reference_length
#
#     if ratio > 1.0:
#         bp = 1.
#     else:
#         bp = math.exp(1 - 1. / ratio)
#
#     bleu = geo_mean * bp
#     return (bleu, precisions, bp, ratio, translation_length, reference_length)


# def codebleu_score(reference_file, translation_file, subword_option=None):
#     """Calculates CodeBLEU score."""
#     max_order = 4
#     smooth = True
#     ref_files = [reference_file]
#     reference_text = []
#     for reference_filename in ref_files:
#         with open(reference_filename) as fh:
#             reference_text.append(fh.readlines())
#     per_segment_references = []
#     for references in zip(*reference_text):
#         reference_list = []
#         for reference in references:
#             reference_list.append(reference.strip().split())
#         per_segment_references.append(reference_list)
#
#     translations = []
#     with open(translation_file) as fh:
#         for line in fh:
#             translations.append(line.strip().split())
#
#     bleu_score, _, _, _, _, _ = compute_bleu(per_segment_references, translations, max_order, smooth)
#     return round(100 * bleu_score, 2)

# Example usage
def evaluate_code_reconstruction(original_code, refactored_code):
    """Evaluates the code reconstruction quality using BLEU and CodeBLEU."""
    # Save the original and refactored code to temporary files
    with open('original_code.py', 'w') as original_file:
        original_file.write(original_code)

    with open('refactored_code.py', 'w') as refactored_file:
        refactored_file.write(refactored_code)

    # Calculate CodeBLEU score
    bleu_score = codebleu_score('original_code.py', 'refactored_code.py')
    print(f"CodeBLEU Score: {bleu_score}")

    # Clean up temporary files (Windows version using os.remove)
    try:
        os.remove("original_code.py")
        os.remove("refactored_code.py")
        print("Temporary files removed successfully.")
    except Exception as e:
        print(f"Error while removing files: {e}")
def evaluate_java_code_reconstruction(original_code, refactored_code):
    """Evaluates the code reconstruction quality using CodeBLEU on Java code."""

    # Step 1: Save the original and refactored code to temporary files
    with open('original_code.java', 'w') as original_file:
        original_file.write(original_code)

    with open('refactored_code.java', 'w') as refactored_file:
        refactored_file.write(refactored_code)

    # Step 2: Tokenize the Java code and compute CodeBLEU score
    bleu_score = codebleu_score('original_code.java', 'refactored_code.java')
    print(f"CodeBLEU Score: {bleu_score}")

    # Step 3: Clean up temporary files (Windows version using os.remove)
    try:
        os.remove("original_code.java")
        os.remove("refactored_code.java")
        print("Temporary files removed successfully.")
    except Exception as e:
        print(f"Error while removing files: {e}")


# def wrap_in_class(method_code):
#     """
#     Wrap method-level code in a temporary class for better evaluation.
#     """
#     return f"public class TempClass {{\n    {method_code}\n}}"


def evaluate_code_with_bleu(original_code, refactored_code):
    # 临时包装方法层面的代码
    wrapped_original_code = wrap_in_class(original_code)
    wrapped_refactored_code = wrap_in_class(refactored_code)

    # 将代码写入临时文件
    with open("original_code.java", "w") as f:
        f.write(wrapped_original_code)

    with open("refactored_code.java", "w") as f:
        f.write(wrapped_refactored_code)

        # Step 2: Tokenize the Java code and compute CodeBLEU score
    bleu_score = codebleu_score('original_code.java', 'refactored_code.java')
    print(f"CodeBLEU Score: {bleu_score}")

    # 打印以调试
    with open("original_code.java", "r") as f:
        print("Original code written:", f.read())  # 检查写入的内容

    with open("refactored_code.java", "r") as f:
        print("Refactored code written:", f.read())  # 检查写入的内容

    # Step 2: Tokenize the Java code and compute CodeBLEU score
    bleu_score = codebleu_score('original_code.java', 'refactored_code.java')
    print(f"CodeBLEU Score: {bleu_score}")
    # Step 3: Clean up temporary files (Windows version using os.remove)
    try:
        os.remove("original_code.java")
        os.remove("refactored_code.java")
        print("Temporary files removed successfully.")
    except Exception as e:
        print(f"Error while removing files: {e}")
    return bleu_score
# Example Java code snippets (Java code is text here)
# original_code = """
# public class Main {
#     public static int sum(int a, int b) {
#         return a + b;
#     }
# }
# """
#
# refactored_code = """
# public class Main {
#     public static int add(int a, int b) {
#         return a + b;
#     }
# }
# """

def compute_bleu(reference_corpus, translation_corpus, max_order=4, smooth=False):
    """Computes BLEU score of translated segments against one or more references."""
    matches_by_order = [0] * max_order
    possible_matches_by_order = [0] * max_order
    reference_length = 0
    translation_length = 0

    for (references, translation) in zip(reference_corpus, translation_corpus):
        reference_length += min(len(r) for r in references)
        translation_length += len(translation)

        merged_ref_ngram_counts = collections.Counter()
        for reference in references:
            merged_ref_ngram_counts |= _get_ngrams(reference, max_order)
        translation_ngram_counts = _get_ngrams(translation, max_order)
        overlap = translation_ngram_counts & merged_ref_ngram_counts
        for ngram in overlap:
            matches_by_order[len(ngram) - 1] += overlap[ngram]
        for order in range(1, max_order + 1):
            possible_matches = len(translation) - order + 1
            if possible_matches > 0:
                possible_matches_by_order[order - 1] += possible_matches

    precisions = [0] * max_order
    for i in range(max_order):
        if smooth:
            precisions[i] = ((matches_by_order[i] + 1.) / (possible_matches_by_order[i] + 1.))
        else:
            precisions[i] = (float(matches_by_order[i]) / possible_matches_by_order[i]) if possible_matches_by_order[i] > 0 else 0.0

    if min(precisions) > 0:
        p_log_sum = sum((1. / max_order) * math.log(p) for p in precisions)
        geo_mean = math.exp(p_log_sum)
    else:
        geo_mean = 0

    ratio = float(translation_length) / reference_length if reference_length > 0 else 0.0
    if ratio > 1.0:
        bp = 1.
    else:
        # 防止 ratio=0
        bp = math.exp(1 - 1. / ratio) if ratio > 0 else 0.0

    bleu = geo_mean * bp
    return (bleu, precisions, bp, ratio, translation_length, reference_length)


def codebleu_score(reference_file, translation_file):
    """Calculates CodeBLEU score (BLEU over tokenized code)."""
    max_order = 4
    smooth = True

    reference_text = []
    with open(reference_file, encoding="utf-8") as fh:
        reference_text.append(fh.readlines())

    per_segment_references = []
    for references in zip(*reference_text):
        reference_list = []
        for reference in references:
            reference_list.append(reference.strip().split())
        per_segment_references.append(reference_list)

    translations = []
    with open(translation_file, encoding="utf-8") as fh:
        for line in fh:
            translations.append(line.strip().split())

    bleu_score, _, _, _, _, _ = compute_bleu(per_segment_references, translations, max_order, smooth)
    return round(100 * bleu_score, 2)


def wrap_in_class(method_code: str) -> str:
    """Wrap method-level code in a temporary class for better evaluation."""
    return f"public class TempClass {{\n{method_code}\n}}"


# -------------------- NEW: extract annotated classes --------------------

CLASS_NAME_RE = re.compile(r"\b(class|interface|enum)\s+([A-Za-z_][A-Za-z0-9_]*)\b")

def _find_matching_brace(src: str, open_brace_idx: int) -> int:
    """Given index of '{', return index of its matching '}' using brace counting."""
    depth = 0
    i = open_brace_idx
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def extract_annotated_classes(java_src: str, target_annotations=None):
    """
    Extract full class blocks that are preceded by target annotations.
    Returns dict: {class_name: class_code_block}
    """
    if target_annotations is None:
        target_annotations = {"RestController", "Controller", "Service"}

    # 允许 @RestController / @Service(...) / @Controller 等
    # 这里用 "@" + 注解名 的模式做触发点
    annot_pattern = re.compile(r"@(" + "|".join(map(re.escape, target_annotations)) + r")\b")

    results = {}
    for m in annot_pattern.finditer(java_src):
        start = m.start()

        # 从注解位置往后找最近的 class/interface/enum
        tail = java_src[start:]
        name_match = CLASS_NAME_RE.search(tail)
        if not name_match:
            continue

        kind, class_name = name_match.group(1), name_match.group(2)
        class_decl_abs = start + name_match.start()

        # 从 class 声明往后找第一个 '{'
        open_brace = java_src.find("{", class_decl_abs)
        if open_brace == -1:
            continue

        close_brace = _find_matching_brace(java_src, open_brace)
        if close_brace == -1:
            continue

        class_block = java_src[start:close_brace + 1].strip()

        # 避免同名覆盖：如果出现重复，保留更长的（更可能是完整的）
        if class_name not in results or len(class_block) > len(results[class_name]):
            results[class_name] = class_block

    return results


def _codebleu_from_strings(a: str, b: str) -> float:
    """Compute CodeBLEU by writing to temp files (keep your existing codebleu_score)."""
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".java", encoding="utf-8") as fa:
        fa.write(a)
        pa = fa.name
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".java", encoding="utf-8") as fb:
        fb.write(b)
        pb = fb.name

    try:
        return codebleu_score(pa, pb)
    finally:
        try:
            os.remove(pa)
        except Exception:
            pass
        try:
            os.remove(pb)
        except Exception:
            pass


def evaluate_code_with_bleu_multi(original_code: str, refactored_code: str,
                                  target_annotations={"RestController", "Controller", "Service"}, average_mode="matched_only"):
    """
    1) 抽取 original/refactored 中带注解的类
    2) 按类名对齐
    3) 逐个计算 CodeBLEU
    4) 平均

    average_mode:
      - "matched_only": 只对两边都存在的类求平均（推荐）
      - "union_as_zero": 并集里缺失的一边按 0 分计入平均
    """
    orig_map = extract_annotated_classes(original_code, target_annotations)
    ref_map = extract_annotated_classes(refactored_code, target_annotations)

    # 如果没抽到类，回退到你原先的“包一层 TempClass”的逻辑（兼容方法片段）
    if not orig_map and not ref_map:
        wrapped_original = wrap_in_class(original_code)
        wrapped_refactored = wrap_in_class(refactored_code)
        return _codebleu_from_strings(wrapped_original, wrapped_refactored)

    orig_names = set(orig_map.keys())
    ref_names = set(ref_map.keys())

    if average_mode == "union_as_zero":
        names = sorted(orig_names | ref_names)
    else:
        names = sorted(orig_names & ref_names)

    if not names:
        # 没有可对齐的类：给一个可解释的输出（这里返回 0）
        return 0.0

    scores = []
    for name in names:
        a = orig_map.get(name, "")
        b = ref_map.get(name, "")
        if average_mode != "union_as_zero" and (not a or not b):
            continue
        score = _codebleu_from_strings(a, b) if (a and b) else 0.0
        scores.append(score)

    return round(sum(scores) / len(scores), 2) if scores else 0.0


if __name__ == "__main__":
    # -------------------- Example usage --------------------

    # avg_bleu = evaluate_code_with_bleu_multi(original_code, refactored_code,
    #                                         target_annotations={"RestController", "Controller", "Service"},
    #                                         average_mode="matched_only")
    # print("Average CodeBLEU:", avg_bleu)

    input_json = {
        "Instruction": [
            "You are a software engineering expert with specialized knowledge in microservices architecture, system evolution, and automated refactoring.",
            "Microservice bad smells refer to poor practices or techniques introduced during the design and development of microservices.",
            "Poor REST API Design is a type of microservice bad smell related to API design, defined as follows: It refers to the improper or unreasonable use of RESTful-style API design in a microservices architecture. Examples include inconsistent naming conventions, unclear API naming, inappropriate use of HTTP methods (GET, POST, PUT, DELETE, etc.) that do not align with business logic, improper versioning or maintenance of APIs, making backward compatibility difficult, and failure to provide appropriate error status codes, error messages, or error handling mechanisms, leading to clients being unable to accurately identify and handle errors.",
            "Poor REST API Design exhibits the following characteristics:",
            {
                "1": "HTTP methods do not conform to REST semantics (e.g., using GET for delete operations).",
                "2": "Resource URI design is non-standard (e.g., using verbs instead of nouns).",
                "3": "Improper use of error status codes (e.g., returning 200 OK for all requests).",
                "4": "Chaotic version management (e.g., mixing `/v1/` and `/v2/`)."
            },
            "Please analyze the following microservice code snippet and determine if it exhibits the {Poor REST API Design} smell.",
            "If present, analyze it according to the following thought chain and propose a reasonable refactoring solution:",
            {
                "1": "Identify the smell: How does this code snippet exhibit Poor REST API Design? In what ways does it violate best practices in microservices architecture?",
                "2": "Analyze the impact: What negative effects does this smell have on the system? (e.g., maintainability, scalability, coupling, performance, etc.)",
                "3": "Determine the optimal refactoring strategy: Eliminate the smell with minimal cost while ensuring functional integrity.",
                "4": "Implement the refactoring solution: Ensure the refactored code is correct, secure, and readable.",
                "5": "Verify the refactoring effect: Confirm whether the smell is completely eliminated after refactoring."
            }
        ],
        "Input": [
            {
                "Code before refactoring": "@RestController\r\n@RequestMapping(value = \"/rest/admin/merchantWithdrawRecord\")\r\n@Transactional(rollbackFor = Exception.class)\r\n@Api(tags = \"后台商家提现记录模块相关接口\", description = \"AdminMerchantWithdrawRecordController\")\r\npublic class AdminMerchantWithdrawRecordController {\r\n\r\n    @Autowired\r\n    private MerchantWithdrawRecordService merchantWithdrawRecordService;\r\n\r\n    @AdminPermission\r\n    @PostMapping(value = \"/auditApplyWithdraw\")\r\n    public BasicResult auditApplyWithdraw(@RequestBody @Validated(value = { ValidGroupOfId.class, ValidGroupOfAudit.class }) MerchantWithdrawRecordParam param) {\r\n        merchantWithdrawRecordService.auditApplyWithdraw(param);\r\n        return BasicResult.success();\r\n    }\r\n}\n\n@Slf4j\r\n@Service\r\npublic class MerchantWithdrawRecordServiceImpl extends ServiceImpl<MerchantWithdrawRecordMapper, MerchantWithdrawRecord> implements MerchantWithdrawRecordService {\r\n\r\n    @Autowired\r\n    private MerchantWithdrawRecordMapper merchantWithdrawRecordMapper;\r\n\r\n    @Autowired\r\n    private MerchantService merchantService;\r\n\r\n    @Autowired\r\n    private WxPayFeignApi wxPayFeignApi;\r\n\r\n    @Autowired\r\n    private MemberFeignApi memberFeignApi;\r\n\r\n    @Autowired\r\n    private MemberTradeRecordFeignApi memberTradeRecordFeignApi;\r\n\r\n    @Autowired\r\n    private MerchantBillingRecordService merchantBillingRecordService;\r\n\r\n    @Override\r\n    public MerchantWithdrawRecord selectByPrimaryKey(Integer id) {\r\n        return merchantWithdrawRecordMapper.selectByPrimaryKey(id);\r\n    }\r\n\r\n    @Override\r\n    public void updateByPrimaryKeySelective(MerchantWithdrawRecord merchantWithdrawRecord) {\r\n        merchantWithdrawRecordMapper.updateByPrimaryKeySelective(merchantWithdrawRecord);\r\n    }\r\n\r\n    @Override\r\n    public void auditApplyWithdraw(MerchantWithdrawRecordParam param) {\r\n        BasicResult basicResult = new BasicResult();\r\n        if (param.getStatus() == Quantity.INT_2 && StringUtils.isBlank(param.getOpinion())) {\r\n            throw new StoneCustomerException(\"审核不通过时，审核意见不能为空\");\r\n        }\r\n        MerchantWithdrawRecord dbMerchantWithdrawRecord = this.selectByPrimaryKey(param.getId());\r\n        if (dbMerchantWithdrawRecord.getAuditStatus() != Quantity.INT_1) {\r\n            throw new StoneCustomerException(\"该提现记录的审核状态错误\");\r\n        }\r\n        Merchant dbMerchant = merchantService.selectByPrimaryKey(dbMerchantWithdrawRecord.getMerchantId());\r\n        if (param.getStatus() == Quantity.INT_1) {\r\n            Member bindMember = memberFeignApi.selectByPrimaryKey(dbMerchant.getMemberId()).getData();\r\n            String orderNo = dbMerchantWithdrawRecord.getOrderNo();\r\n            TransfersDto transfersDto = new TransfersDto();\r\n            transfersDto.setOpenid(bindMember.getOpenId());\r\n            transfersDto.setAmount(dbMerchantWithdrawRecord.getWithdrawAmount().doubleValue());\r\n            transfersDto.setRe_user_name(dbMerchant.getRealName());\r\n            transfersDto.setPartner_trade_no(orderNo);\r\n            transfersDto.setDesc(\"暹罗外卖-商家提现到账\");\r\n            boolean isPaySuccess = wxPayFeignApi.payToBalance(transfersDto).getData();\r\n            if (!isPaySuccess) {\r\n                throw new StoneCustomerException(\"打款失败，请联系管理员\");\r\n            }\r\n            MerchantWithdrawRecord updateMerchantWithdrawRecord = new MerchantWithdrawRecord();\r\n            updateMerchantWithdrawRecord.setId(param.getId());\r\n            updateMerchantWithdrawRecord.setAuditStatus(Quantity.INT_2);\r\n            updateMerchantWithdrawRecord.setAuditTime(new Date());\r\n            updateMerchantWithdrawRecord.setUpdateTime(new Date());\r\n            this.updateByPrimaryKeySelective(updateMerchantWithdrawRecord);\r\n            MemberTradeRecord insertMemberTradeRecord = new MemberTradeRecord();\r\n            insertMemberTradeRecord.setMerchantId(dbMerchant.getId());\r\n            insertMemberTradeRecord.setOutTradeNo(orderNo);\r\n            insertMemberTradeRecord.setType(Quantity.INT_4);\r\n            insertMemberTradeRecord.setPaymentMode(Quantity.INT_1);\r\n            insertMemberTradeRecord.setAmount(dbMerchantWithdrawRecord.getWithdrawAmount());\r\n            insertMemberTradeRecord.setStatus(Quantity.INT_2);\r\n            insertMemberTradeRecord.setCreateTime(new Date());\r\n            insertMemberTradeRecord.setUpdateTime(new Date());\r\n            memberTradeRecordFeignApi.insertSelective(insertMemberTradeRecord);\r\n        } else if (param.getStatus() == Quantity.INT_2) {\r\n            MerchantWithdrawRecord updateMerchantWithdrawRecord = new MerchantWithdrawRecord();\r\n            updateMerchantWithdrawRecord.setId(param.getId());\r\n            updateMerchantWithdrawRecord.setAuditStatus(Quantity.INT_3);\r\n            updateMerchantWithdrawRecord.setAuditReason(param.getOpinion());\r\n            updateMerchantWithdrawRecord.setAuditTime(new Date());\r\n            updateMerchantWithdrawRecord.setUpdateTime(new Date());\r\n            this.updateByPrimaryKeySelective(updateMerchantWithdrawRecord);\r\n            BigDecimal totalAmount = dbMerchantWithdrawRecord.getActualAmount().add(dbMerchantWithdrawRecord.getPlatformFee()).setScale(2, BigDecimal.ROUND_HALF_UP);\r\n            BigDecimal updateBalance = dbMerchant.getBalance().add(totalAmount).setScale(2, BigDecimal.ROUND_HALF_UP);\r\n            ;\r\n            BigDecimal updateWithdrawableBalance = dbMerchant.getWithdrawableBalance().add(totalAmount).setScale(2, BigDecimal.ROUND_HALF_UP);\r\n            ;\r\n            Merchant updateMerchant = new Merchant();\r\n            updateMerchant.setId(dbMerchant.getId());\r\n            updateMerchant.setBalance(updateBalance);\r\n            updateMerchant.setWithdrawableBalance(updateWithdrawableBalance);\r\n            updateMerchant.setUpdateTime(new Date());\r\n            merchantService.updateByPrimaryKeySelective(updateMerchant);\r\n            MerchantBillingRecord merchantBillingRecord = new MerchantBillingRecord();\r\n            merchantBillingRecord.setMerchantId(dbMerchantWithdrawRecord.getMerchantId());\r\n            merchantBillingRecord.setType(Quantity.INT_3);\r\n            merchantBillingRecord.setOperateType(Quantity.INT_1);\r\n            merchantBillingRecord.setCoinType(Quantity.INT_1);\r\n            merchantBillingRecord.setNumber(totalAmount);\r\n            merchantBillingRecord.setMessage(\"商家提现失败退回 -- 订单号\" + dbMerchantWithdrawRecord.getOrderNo());\r\n            merchantBillingRecord.setCreateTime(new Date());\r\n            merchantBillingRecordService.insertSelective(merchantBillingRecord);\r\n        }\r\n    }\r\n}\n@Slf4j\r\n@Service\r\npublic class MerchantServiceImpl implements MerchantService {\r\n\r\n    @Autowired\r\n    private MerchantMapper merchantMapper;\r\n\r\n    public Merchant selectByPrimaryKey(Integer id) {\r\n        return merchantMapper.selectByPrimaryKey(id);\r\n    }\r\n\r\n    public void updateByPrimaryKeySelective(Merchant record) {\r\n        merchantMapper.updateByPrimaryKeySelective(record);\r\n    }\r\n}\n@RestController\r\npublic class MemberFeignProvider implements MemberFeignApi {\r\n\r\n    @Autowired\r\n    private MemberService memberService;\r\n\r\n    public BasicResult selectByPrimaryKey(@RequestParam(\"id\") Integer id) {\r\n        return BasicResult.success(memberService.selectByPrimaryKey(id));\r\n    }\r\n}\n@Data\r\n@Slf4j\r\n@Service\r\npublic class MemberServiceImpl implements MemberService {\r\n\r\n    @Autowired\r\n    private MemberMapper memberMapper;\r\n\r\n    public Member selectByPrimaryKey(Integer id) {\r\n        return memberMapper.selectByPrimaryKey(id);\r\n    }\r\n}\n@RestController\r\npublic class WxPayFeignProvider implements WxPayFeignApi {\r\n\r\n    @Autowired\r\n    private WxPayService wxPayService;\r\n\r\n    @Override\r\n    public BasicResult<Boolean> payToBalance(TransfersDto model) {\r\n        return BasicResult.success(wxPayService.payToBalance(model));\r\n    }\r\n}\n@Data\r\n@Slf4j\r\n@Service\r\npublic class WxPayService {\r\n\r\n    @Autowired\r\n    private WxPayConfig wxPayConfig;\r\n\r\n    @Autowired\r\n    private WxPublicPlatformNotifyService wxPublicPlatformNotifyService;\r\n\r\n    private static RequestConfig requestConfig;\r\n\r\n    private static CloseableHttpClient httpClient;\r\n\r\n    public boolean payToBalance(TransfersDto model) {\r\n        if (!this.getProfilesActive().equals(\"prod\")) {\r\n            return true;\r\n        }\r\n        try {\r\n            String paramStr = createLinkString(model);\r\n            String mysign = paramStr + \"&key=\" + wxPayConfig.getMchKey();\r\n            String sign = DigestUtils.md5Hex(mysign).toUpperCase();\r\n            StringBuilder reqXmlStr = new StringBuilder();\r\n            reqXmlStr.append(\"<xml>\");\r\n            reqXmlStr.append(\"<mchid>\" + wxPayConfig.getMchId() + \"</mchid>\");\r\n            reqXmlStr.append(\"<mch_appid>\" + wxPayConfig.getAppId() + \"</mch_appid>\");\r\n            reqXmlStr.append(\"<nonce_str>\" + model.getNonce_str() + \"</nonce_str>\");\r\n            reqXmlStr.append(\"<check_name>\" + model.getCheck_name() + \"</check_name>\");\r\n            reqXmlStr.append(\"<re_user_name>\" + model.getRe_user_name() + \"</re_user_name>\");\r\n            reqXmlStr.append(\"<openid>\" + model.getOpenid() + \"</openid>\");\r\n            reqXmlStr.append(\"<amount>\" + model.getAmount() + \"</amount>\");\r\n            reqXmlStr.append(\"<desc>\" + model.getDesc() + \"</desc>\");\r\n            reqXmlStr.append(\"<sign>\" + sign + \"</sign>\");\r\n            reqXmlStr.append(\"<partner_trade_no>\" + model.getPartner_trade_no() + \"</partner_trade_no>\");\r\n            reqXmlStr.append(\"</xml>\");\r\n            log.info(\"request xml = \" + reqXmlStr);\r\n            String result = httpsRequest(wxPayConfig.getPayToBalanceUrl(), reqXmlStr.toString());\r\n            log.info((\"response xml = \" + result));\r\n            Map notifyMap = PayUtil.doXMLParse(result);\r\n            if (\"SUCCESS\".equals(notifyMap.get(\"return_code\"))) {\r\n                if (\"SUCCESS\".equals(notifyMap.get(\"result_code\"))) {\r\n                } else {\r\n                    String errorMsg = \"\";\r\n                    String err_code = (String) notifyMap.get(\"err_code\");\r\n                    String err_code_des = (String) notifyMap.get(\"err_code_des\");\r\n                    errorMsg = model.getPartner_trade_no() + \"订单企业付款到零钱失败，err_code : \" + err_code + \"，err_code_des : \" + err_code_des;\r\n                    log.error(errorMsg);\r\n                    wxPublicPlatformNotifyService.sendFatalErrorMessage(WxPublicPlatformNotifyService.jpOpenId, errorMsg, CommonUtils.getFunctionLocation(), \"无\", new Date(), \"请管理员及时处理\");\r\n                    return false;\r\n                }\r\n            } else {\r\n                String return_msg = (String) notifyMap.get(\"return_msg\");\r\n                String errorMsg = model.getPartner_trade_no() + \"订单企业付款到零钱失败，return_msg : \" + return_msg;\r\n                log.error(errorMsg);\r\n                wxPublicPlatformNotifyService.sendFatalErrorMessage(WxPublicPlatformNotifyService.jpOpenId, errorMsg, CommonUtils.getFunctionLocation(), \"无\", new Date(), \"请管理员及时处理\");\r\n                return false;\r\n            }\r\n        } catch (Exception e) {\r\n            e.printStackTrace();\r\n            log.error(e.toString(), e);\r\n            String errorMsg = model.getPartner_trade_no() + \"订单企业付款到零钱失败，catch Exception : \" + e.toString();\r\n            wxPublicPlatformNotifyService.sendFatalErrorMessage(WxPublicPlatformNotifyService.jpOpenId, errorMsg, CommonUtils.getFunctionLocation(), \"无\", new Date(), \"请管理员及时处理\");\r\n            return false;\r\n        }\r\n        return true;\r\n    }\r\n\r\n    private String createLinkString(TransfersDto model) {\r\n        Map<String, Object> paramMap = new HashMap<String, Object>();\r\n        model.setNonce_str(getNonce_str());\r\n        paramMap.put(\"mch_appid\", wxPayConfig.getAppId());\r\n        paramMap.put(\"mchid\", wxPayConfig.getMchId());\r\n        paramMap.put(\"openid\", model.getOpenid());\r\n        paramMap.put(\"amount\", model.getAmount());\r\n        paramMap.put(\"check_name\", model.getCheck_name());\r\n        paramMap.put(\"re_user_name\", model.getRe_user_name());\r\n        paramMap.put(\"desc\", model.getDesc());\r\n        paramMap.put(\"partner_trade_no\", model.getPartner_trade_no());\r\n        paramMap.put(\"nonce_str\", model.getNonce_str());\r\n        List<String> keys = new ArrayList(paramMap.keySet());\r\n        Collections.sort(keys);\r\n        String prestr = \"\";\r\n        for (int i = 0; i < keys.size(); i++) {\r\n            String key = keys.get(i);\r\n            Object value = (Object) paramMap.get(key);\r\n            if (i == keys.size() - 1) {\r\n                prestr = prestr + key + \"=\" + value;\r\n            } else {\r\n                prestr = prestr + key + \"=\" + value + \"&\";\r\n            }\r\n        }\r\n        return prestr;\r\n    }\r\n\r\n    private static String getNonce_str() {\r\n        String base = \"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789\";\r\n        Random random = new Random();\r\n        StringBuilder sb = new StringBuilder();\r\n        for (int i = 0; i < 15; i++) {\r\n            int number = random.nextInt(base.length());\r\n            sb.append(base.charAt(number));\r\n        }\r\n        return sb.toString();\r\n    }\r\n\r\n    private void initCert() throws Exception {\r\n        String key = wxPayConfig.getMchId();\r\n        KeyStore keyStore = KeyStore.getInstance(\"pkcs12\");\r\n        ClassPathResource classPathResource = new ClassPathResource(\"wx_cert/apiclient_cert.p12\");\r\n        InputStream instream = classPathResource.getInputStream();\r\n        try {\r\n            keyStore.load(instream, key.toCharArray());\r\n        } finally {\r\n            instream.close();\r\n        }\r\n        SSLContext sslcontext = SSLContexts.custom().loadKeyMaterial(keyStore, key.toCharArray()).build();\r\n        SSLConnectionSocketFactory sslsf = new SSLConnectionSocketFactory(sslcontext, null, null, SSLConnectionSocketFactory.BROWSER_COMPATIBLE_HOSTNAME_VERIFIER);\r\n        httpClient = HttpClients.custom().setSSLSocketFactory(sslsf).build();\r\n    }\r\n\r\n    public String httpsRequest(String url, String xmlObj) throws Exception {\r\n        initCert();\r\n        String result = null;\r\n        HttpPost httpPost = new HttpPost(url);\r\n        StringEntity postEntity = new StringEntity(xmlObj, \"UTF-8\");\r\n        httpPost.addHeader(\"Content-Type\", \"text/xml\");\r\n        httpPost.setEntity(postEntity);\r\n        httpPost.setConfig(requestConfig);\r\n        try {\r\n            HttpResponse response = httpClient.execute(httpPost);\r\n            HttpEntity entity = response.getEntity();\r\n            result = EntityUtils.toString(entity, \"UTF-8\");\r\n        } catch (ConnectionPoolTimeoutException e) {\r\n        } catch (ConnectTimeoutException e) {\r\n        } catch (SocketTimeoutException e) {\r\n        } catch (Exception e) {\r\n        } finally {\r\n            httpPost.abort();\r\n        }\r\n        return result;\r\n    }\r\n}\n@Data\r\n@Component\r\n@ConfigurationProperties(value = \"wxpay\")\r\npublic class WxPayConfig {\r\n}\n@Slf4j\r\n@Service\r\npublic class WxPublicPlatformNotifyService {\r\n\r\n    public void sendFatalErrorMessage(String openId, String title, String functionLocation, String errorCode, Date createTime, String remark) {\r\n        String appid = \"wx2e1a8193d3ed12fe\";\r\n        String access_token = this.getAccessToken();\r\n        Map data = new HashMap();\r\n        Map subMap = new HashMap();\r\n        subMap.put(\"value\", title);\r\n        data.put(\"first\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", functionLocation);\r\n        data.put(\"keyword1\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", errorCode);\r\n        data.put(\"keyword2\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", DateUtilsPlus.formatDate(createTime, \"yyyy-MM-dd HH:mm:ss\"));\r\n        data.put(\"keyword3\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", remark);\r\n        data.put(\"remark\", subMap);\r\n        Map paramsMap = new HashMap();\r\n        paramsMap.put(\"access_token\", access_token);\r\n        paramsMap.put(\"touser\", openId);\r\n        paramsMap.put(\"template_id\", \"sU2nDXMiZl1Jjm_5rLRqzD0OCWPVlSMNjN3ixbZU9rE\");\r\n        paramsMap.put(\"appid\", appid);\r\n        paramsMap.put(\"data\", data);\r\n        try {\r\n            HttpPost httpPost = new HttpPost(\"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token=\" + access_token);\r\n            httpPost.setEntity(new StringEntity(GsonUtils.toJson(paramsMap), HTTP.UTF_8));\r\n            HttpResponse httpResponse = new DefaultHttpClient().execute(httpPost);\r\n            Map<String, Object> map = GsonUtils.toMap(EntityUtils.toString(httpResponse.getEntity(), StandardCharsets.UTF_8));\r\n            if ((double) map.get(\"errcode\") != 0) {\r\n                log.debug(\"\\n\\n微信公众号-发送消息失败，errcode=\".concat(map.get(\"errcode\").toString()).concat(\"，errmsg=\").concat(map.get(\"errmsg\").toString()));\r\n            }\r\n        } catch (IOException e) {\r\n            e.printStackTrace();\r\n        }\r\n    }\r\n\r\n    private String getAccessToken() {\r\n        String appid = \"wxd28950054b3c01ff\";\r\n        String secret = \"d0054fc133b5dffae28050e33a5e1873\";\r\n        String access_token = \"\";\r\n        try {\r\n            HttpGet httpGet = new HttpGet(\"https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid=\" + appid + \"&secret=\" + secret);\r\n            HttpResponse httpResponseGetToken = new DefaultHttpClient().execute(httpGet);\r\n            Map<String, Object> map = GsonUtils.toMap(EntityUtils.toString(httpResponseGetToken.getEntity(), StandardCharsets.UTF_8));\r\n            if (map.get(\"access_token\") == null) {\r\n                log.debug(\"\\n\\n微信公众号-获取access_token失败，errcode=\".concat(map.get(\"errcode\").toString()).concat(\"，errmsg=\").concat(map.get(\"errmsg\").toString()));\r\n            }\r\n            access_token = (String) map.get(\"access_token\");\r\n        } catch (IOException e) {\r\n            e.printStackTrace();\r\n        }\r\n        return access_token;\r\n    }\r\n}\n@Slf4j\r\n@RestController\r\npublic class MemberTradeRecordFeignProvider implements MemberTradeRecordFeignApi {\r\n\r\n    @Autowired\r\n    private MemberTradeRecordService memberTradeRecordService;\r\n\r\n    public BasicResult insertSelective(MemberTradeRecord memberTradeRecord) {\r\n        log.debug(\"\\n\\n》》》 insertSelective - memberTradeRecord = \" + JSON.toJSONString(memberTradeRecord));\r\n        memberTradeRecordService.insertSelective(memberTradeRecord);\r\n        return BasicResult.success(memberTradeRecord.getId());\r\n    }\r\n}\n@Service\r\npublic class MemberTradeRecordServiceImpl implements MemberTradeRecordService {\r\n\r\n    @Autowired\r\n    private MemberTradeRecordMapper memberTradeRecordMapper;\r\n\r\n    public void insertSelective(MemberTradeRecord record) {\r\n        memberTradeRecordMapper.insertSelective(record);\r\n    }\r\n}\n@Service\r\npublic class MerchantBillingRecordServiceImpl implements MerchantBillingRecordService {\r\n\r\n    @Autowired\r\n    private MerchantBillingRecordMapper merchantBillingRecordMapper;\r\n\r\n    @Override\r\n    public void insertSelective(MerchantBillingRecord merchantBillingRecord) {\r\n        merchantBillingRecordMapper.insertSelective(merchantBillingRecord);\r\n    }\r\n}"
            }
        ],
        "Output": {
            "detected": "True",
            "issue": "Poor REST API Design: Inappropriate status code handling for invalid/missing parameters",
            "impact": "ISO 25010 Impact:\n **Functional Suitability (Accuracy)**: Returns 200 OK when parameters are missing or invalid\n **Usability (Error Prevention)**: Clients cannot distinguish between empty results and invalid requests",
            "solution": "Refactoring Steps:\n1. Validate petIds parameter existence and format\n2. Return 400 Bad Request for missing/empty parameters\n3. Return 404 Not Found only if explicitly required by business rules",
            "Code after refactoring": "@RestController\r\n@RequestMapping(value = \"/rest/admin/merchantWithdrawRecord\")\r\n@Transactional(rollbackFor = Exception.class)\r\n@Api(tags = \"后台商家提现记录模块相关接口\", description = \"AdminMerchantWithdrawRecordController\")\r\npublic class AdminMerchantWithdrawRecordController {\r\n\r\n    @Autowired\r\n    private MerchantWithdrawRecordService merchantWithdrawRecordService;\r\n\r\n    @AdminPermission\r\n    @PatchMapping(value = \"/{id}\")\r\n    public BasicResult auditMerchantWithdrawRecord(@PathVariable(\"id\") Integer id,\r\n                                                  @RequestBody @Validated(value = { ValidGroupOfAudit.class }) MerchantWithdrawRecordParam param) {\r\n        param.setId(id);\r\n        merchantWithdrawRecordService.auditApplyWithdraw(param);\r\n        return BasicResult.success();\r\n    }\r\n}\n\n@Slf4j\r\n@Service\r\npublic class MerchantWithdrawRecordServiceImpl extends ServiceImpl<MerchantWithdrawRecordMapper, MerchantWithdrawRecord> implements MerchantWithdrawRecordService {\r\n\r\n    @Autowired\r\n    private MerchantWithdrawRecordMapper merchantWithdrawRecordMapper;\r\n\r\n    @Autowired\r\n    private MerchantService merchantService;\r\n\r\n    @Autowired\r\n    private WxPayFeignApi wxPayFeignApi;\r\n\r\n    @Autowired\r\n    private MemberFeignApi memberFeignApi;\r\n\r\n    @Autowired\r\n    private MemberTradeRecordFeignApi memberTradeRecordFeignApi;\r\n\r\n    @Autowired\r\n    private MerchantBillingRecordService merchantBillingRecordService;\r\n\r\n    @Override\r\n    public MerchantWithdrawRecord selectByPrimaryKey(Integer id) {\r\n        return merchantWithdrawRecordMapper.selectByPrimaryKey(id);\r\n    }\r\n\r\n    @Override\r\n    public void updateByPrimaryKeySelective(MerchantWithdrawRecord merchantWithdrawRecord) {\r\n        merchantWithdrawRecordMapper.updateByPrimaryKeySelective(merchantWithdrawRecord);\r\n    }\r\n\r\n    @Override\r\n    public void auditApplyWithdraw(MerchantWithdrawRecordParam param) {\r\n        BasicResult basicResult = new BasicResult();\r\n        if (param.getStatus() == Quantity.INT_2 && StringUtils.isBlank(param.getOpinion())) {\r\n            throw new StoneCustomerException(\"审核不通过时，审核意见不能为空\");\r\n        }\r\n        MerchantWithdrawRecord dbMerchantWithdrawRecord = this.selectByPrimaryKey(param.getId());\r\n        if (dbMerchantWithdrawRecord.getAuditStatus() != Quantity.INT_1) {\r\n            throw new StoneCustomerException(\"该提现记录的审核状态错误\");\r\n        }\r\n        Merchant dbMerchant = merchantService.selectByPrimaryKey(dbMerchantWithdrawRecord.getMerchantId());\r\n        if (param.getStatus() == Quantity.INT_1) {\r\n            Member bindMember = memberFeignApi.selectByPrimaryKey(dbMerchant.getMemberId()).getData();\r\n            String orderNo = dbMerchantWithdrawRecord.getOrderNo();\r\n            TransfersDto transfersDto = new TransfersDto();\r\n            transfersDto.setOpenid(bindMember.getOpenId());\r\n            transfersDto.setAmount(dbMerchantWithdrawRecord.getWithdrawAmount().doubleValue());\r\n            transfersDto.setRe_user_name(dbMerchant.getRealName());\r\n            transfersDto.setPartner_trade_no(orderNo);\r\n            transfersDto.setDesc(\"曹罗外卖-商家提现到账\");\r\n            boolean isPaySuccess = wxPayFeignApi.payToBalance(transfersDto).getData();\r\n            if (!isPaySuccess) {\r\n                throw new StoneCustomerException(\"打款失败，请联系管理员\");\r\n            }\r\n            MerchantWithdrawRecord updateMerchantWithdrawRecord = new MerchantWithdrawRecord();\r\n            updateMerchantWithdrawRecord.setId(param.getId());\r\n            updateMerchantWithdrawRecord.setAuditStatus(Quantity.INT_2);\r\n            updateMerchantWithdrawRecord.setAuditTime(new Date());\r\n            updateMerchantWithdrawRecord.setUpdateTime(new Date());\r\n            this.updateByPrimaryKeySelective(updateMerchantWithdrawRecord);\r\n            MemberTradeRecord insertMemberTradeRecord = new MemberTradeRecord();\r\n            insertMemberTradeRecord.setMerchantId(dbMerchant.getId());\r\n            insertMemberTradeRecord.setOutTradeNo(orderNo);\r\n            insertMemberTradeRecord.setType(Quantity.INT_4);\r\n            insertMemberTradeRecord.setPaymentMode(Quantity.INT_1);\r\n            insertMemberTradeRecord.setAmount(dbMerchantWithdrawRecord.getWithdrawAmount());\r\n            insertMemberTradeRecord.setStatus(Quantity.INT_2);\r\n            insertMemberTradeRecord.setCreateTime(new Date());\r\n            insertMemberTradeRecord.setUpdateTime(new Date());\r\n            memberTradeRecordFeignApi.insertSelective(insertMemberTradeRecord);\r\n        } else if (param.getStatus() == Quantity.INT_2) {\r\n            MerchantWithdrawRecord updateMerchantWithdrawRecord = new MerchantWithdrawRecord();\r\n            updateMerchantWithdrawRecord.setId(param.getId());\r\n            updateMerchantWithdrawRecord.setAuditStatus(Quantity.INT_3);\r\n            updateMerchantWithdrawRecord.setAuditReason(param.getOpinion());\r\n            updateMerchantWithdrawRecord.setAuditTime(new Date());\r\n            updateMerchantWithdrawRecord.setUpdateTime(new Date());\r\n            this.updateByPrimaryKeySelective(updateMerchantWithdrawRecord);\r\n            BigDecimal totalAmount = dbMerchantWithdrawRecord.getActualAmount().add(dbMerchantWithdrawRecord.getPlatformFee()).setScale(2, BigDecimal.ROUND_HALF_UP);\r\n            BigDecimal updateBalance = dbMerchant.getBalance().add(totalAmount).setScale(2, BigDecimal.ROUND_HALF_UP);\r\n            ;\r\n            BigDecimal updateWithdrawableBalance = dbMerchant.getWithdrawableBalance().add(totalAmount).setScale(2, BigDecimal.ROUND_HALF_UP);\r\n            ;\r\n            Merchant updateMerchant = new Merchant();\r\n            updateMerchant.setId(dbMerchant.getId());\r\n            updateMerchant.setBalance(updateBalance);\r\n            updateMerchant.setWithdrawableBalance(updateWithdrawableBalance);\r\n            updateMerchant.setUpdateTime(new Date());\r\n            merchantService.updateByPrimaryKeySelective(updateMerchant);\r\n            MerchantBillingRecord merchantBillingRecord = new MerchantBillingRecord();\r\n            merchantBillingRecord.setMerchantId(dbMerchantWithdrawRecord.getMerchantId());\r\n            merchantBillingRecord.setType(Quantity.INT_3);\r\n            merchantBillingRecord.setOperateType(Quantity.INT_1);\r\n            merchantBillingRecord.setCoinType(Quantity.INT_1);\r\n            merchantBillingRecord.setNumber(totalAmount);\r\n            merchantBillingRecord.setMessage(\"商家提现失败退回 -- 订单号\" + dbMerchantWithdrawRecord.getOrderNo());\r\n            merchantBillingRecord.setCreateTime(new Date());\r\n            merchantBillingRecordService.insertSelective(merchantBillingRecord);\r\n        }\r\n    }\r\n}\n@Slf4j\r\n@Service\r\npublic class MerchantServiceImpl implements MerchantService {\r\n\r\n    @Autowired\r\n    private MerchantMapper merchantMapper;\r\n\r\n    public Merchant selectByPrimaryKey(Integer id) {\r\n        return merchantMapper.selectByPrimaryKey(id);\r\n    }\r\n\r\n    public void updateByPrimaryKeySelective(Merchant record) {\r\n        merchantMapper.updateByPrimaryKeySelective(record);\r\n    }\r\n}\n@RestController\r\npublic class MemberFeignProvider implements MemberFeignApi {\r\n\r\n    @Autowired\r\n    private MemberService memberService;\r\n\r\n    public BasicResult selectByPrimaryKey(@RequestParam(\"id\") Integer id) {\r\n        return BasicResult.success(memberService.selectByPrimaryKey(id));\r\n    }\r\n}\n@Data\r\n@Slf4j\r\n@Service\r\npublic class MemberServiceImpl implements MemberService {\r\n\r\n    @Autowired\r\n    private MemberMapper memberMapper;\r\n\r\n    public Member selectByPrimaryKey(Integer id) {\r\n        return memberMapper.selectByPrimaryKey(id);\r\n    }\r\n}\n@RestController\r\npublic class WxPayFeignProvider implements WxPayFeignApi {\r\n\r\n    @Autowired\r\n    private WxPayService wxPayService;\r\n\r\n    @Override\r\n    public BasicResult<Boolean> payToBalance(TransfersDto model) {\r\n        return BasicResult.success(wxPayService.payToBalance(model));\r\n    }\r\n}\n@Data\r\n@Slf4j\r\n@Service\r\npublic class WxPayService {\r\n\r\n    @Autowired\r\n    private WxPayConfig wxPayConfig;\r\n\r\n    @Autowired\r\n    private WxPublicPlatformNotifyService wxPublicPlatformNotifyService;\r\n\r\n    private static RequestConfig requestConfig;\r\n\r\n    private static CloseableHttpClient httpClient;\r\n\r\n    public boolean payToBalance(TransfersDto model) {\r\n        if (!this.getProfilesActive().equals(\"prod\")) {\r\n            return true;\r\n        }\r\n        try {\r\n            String paramStr = createLinkString(model);\r\n            String mysign = paramStr + \"&key=\" + wxPayConfig.getMchKey();\r\n            String sign = DigestUtils.md5Hex(mysign).toUpperCase();\r\n            StringBuilder reqXmlStr = new StringBuilder();\r\n            reqXmlStr.append(\"<xml>\");\r\n            reqXmlStr.append(\"<mchid>\" + wxPayConfig.getMchId() + \"</mchid>\");\r\n            reqXmlStr.append(\"<mch_appid>\" + wxPayConfig.getAppId() + \"</mch_appid>\");\r\n            reqXmlStr.append(\"<nonce_str>\" + model.getNonce_str() + \"</nonce_str>\");\r\n            reqXmlStr.append(\"<check_name>\" + model.getCheck_name() + \"</check_name>\");\r\n            reqXmlStr.append(\"<re_user_name>\" + model.getRe_user_name() + \"</re_user_name>\");\r\n            reqXmlStr.append(\"<openid>\" + model.getOpenid() + \"</openid>\");\r\n            reqXmlStr.append(\"<amount>\" + model.getAmount() + \"</amount>\");\r\n            reqXmlStr.append(\"<desc>\" + model.getDesc() + \"</desc>\");\r\n            reqXmlStr.append(\"<sign>\" + sign + \"</sign>\");\r\n            reqXmlStr.append(\"<partner_trade_no>\" + model.getPartner_trade_no() + \"</partner_trade_no>\");\r\n            reqXmlStr.append(\"</xml>\");\r\n            log.info(\"request xml = \" + reqXmlStr);\r\n            String result = httpsRequest(wxPayConfig.getPayToBalanceUrl(), reqXmlStr.toString());\r\n            log.info((\"response xml = \" + result));\r\n            Map notifyMap = PayUtil.doXMLParse(result);\r\n            if (\"SUCCESS\".equals(notifyMap.get(\"return_code\"))) {\r\n                if (\"SUCCESS\".equals(notifyMap.get(\"result_code\"))) {\r\n                } else {\r\n                    String errorMsg = \"\";\r\n                    String err_code = (String) notifyMap.get(\"err_code\");\r\n                    String err_code_des = (String) notifyMap.get(\"err_code_des\");\r\n                    errorMsg = model.getPartner_trade_no() + \"订单企业付款到零钱失败，err_code : \" + err_code + \"，err_code_des : \" + err_code_des;\r\n                    log.error(errorMsg);\r\n                    wxPublicPlatformNotifyService.sendFatalErrorMessage(WxPublicPlatformNotifyService.jpOpenId, errorMsg, CommonUtils.getFunctionLocation(), \"无\", new Date(), \"请管理员及时处理\");\r\n                    return false;\r\n                }\r\n            } else {\r\n                String return_msg = (String) notifyMap.get(\"return_msg\");\r\n                String errorMsg = model.getPartner_trade_no() + \"订单企业付款到零钱失败，return_msg : \" + return_msg;\r\n                log.error(errorMsg);\r\n                wxPublicPlatformNotifyService.sendFatalErrorMessage(WxPublicPlatformNotifyService.jpOpenId, errorMsg, CommonUtils.getFunctionLocation(), \"无\", new Date(), \"请管理员及时处理\");\r\n                return false;\r\n            }\r\n        } catch (Exception e) {\r\n            e.printStackTrace();\r\n            log.error(e.toString(), e);\r\n            String errorMsg = model.getPartner_trade_no() + \"订单企业付款到零钱失败，catch Exception : \" + e.toString();\r\n            wxPublicPlatformNotifyService.sendFatalErrorMessage(WxPublicPlatformNotifyService.jpOpenId, errorMsg, CommonUtils.getFunctionLocation(), \"无\", new Date(), \"请管理员及时处理\");\r\n            return false;\r\n        }\r\n        return true;\r\n    }\r\n\r\n    private String createLinkString(TransfersDto model) {\r\n        Map<String, Object> paramMap = new HashMap<String, Object>();\r\n        model.setNonce_str(getNonce_str());\r\n        paramMap.put(\"mch_appid\", wxPayConfig.getAppId());\r\n        paramMap.put(\"mchid\", wxPayConfig.getMchId());\r\n        paramMap.put(\"openid\", model.getOpenid());\r\n        paramMap.put(\"amount\", model.getAmount());\r\n        paramMap.put(\"check_name\", model.getCheck_name());\r\n        paramMap.put(\"re_user_name\", model.getRe_user_name());\r\n        paramMap.put(\"desc\", model.getDesc());\r\n        paramMap.put(\"partner_trade_no\", model.getPartner_trade_no());\r\n        paramMap.put(\"nonce_str\", model.getNonce_str());\r\n        List<String> keys = new ArrayList(paramMap.keySet());\r\n        Collections.sort(keys);\r\n        String prestr = \"\";\r\n        for (int i = 0; i < keys.size(); i++) {\r\n            String key = keys.get(i);\r\n            Object value = (Object) paramMap.get(key);\r\n            if (i == keys.size() - 1) {\r\n                prestr = prestr + key + \"=\" + value;\r\n            } else {\r\n                prestr = prestr + key + \"=\" + value + \"&\";\r\n            }\r\n        }\r\n        return prestr;\r\n    }\r\n\r\n    private static String getNonce_str() {\r\n        String base = \"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789\";\r\n        Random random = new Random();\r\n        StringBuilder sb = new StringBuilder();\r\n        for (int i = 0; i < 15; i++) {\r\n            int number = random.nextInt(base.length());\r\n            sb.append(base.charAt(number));\r\n        }\r\n        return sb.toString();\r\n    }\r\n\r\n    private void initCert() throws Exception {\r\n        String key = wxPayConfig.getMchId();\r\n        KeyStore keyStore = KeyStore.getInstance(\"pkcs12\");\r\n        ClassPathResource classPathResource = new ClassPathResource(\"wx_cert/apiclient_cert.p12\");\r\n        InputStream instream = classPathResource.getInputStream();\r\n        try {\r\n            keyStore.load(instream, key.toCharArray());\r\n        } finally {\r\n            instream.close();\r\n        }\r\n        SSLContext sslcontext = SSLContexts.custom().loadKeyMaterial(keyStore, key.toCharArray()).build();\r\n        SSLConnectionSocketFactory sslsf = new SSLConnectionSocketFactory(sslcontext, null, null, SSLConnectionSocketFactory.BROWSER_COMPATIBLE_HOSTNAME_VERIFIER);\r\n        httpClient = HttpClients.custom().setSSLSocketFactory(sslsf).build();\r\n    }\r\n\r\n    public String httpsRequest(String url, String xmlObj) throws Exception {\r\n        initCert();\r\n        String result = null;\r\n        HttpPost httpPost = new HttpPost(url);\r\n        StringEntity postEntity = new StringEntity(xmlObj, \"UTF-8\");\r\n        httpPost.addHeader(\"Content-Type\", \"text/xml\");\r\n        httpPost.setEntity(postEntity);\r\n        httpPost.setConfig(requestConfig);\r\n        try {\r\n            HttpResponse response = httpClient.execute(httpPost);\r\n            HttpEntity entity = response.getEntity();\r\n            result = EntityUtils.toString(entity, \"UTF-8\");\r\n        } catch (ConnectionPoolTimeoutException e) {\r\n        } catch (ConnectTimeoutException e) {\r\n        } catch (SocketTimeoutException e) {\r\n        } catch (Exception e) {\r\n        } finally {\r\n            httpPost.abort();\r\n        }\r\n        return result;\r\n    }\r\n}\n@Data\r\n@Component\r\n@ConfigurationProperties(value = \"wxpay\")\r\npublic class WxPayConfig {\r\n}\n@Slf4j\r\n@Service\r\npublic class WxPublicPlatformNotifyService {\r\n\r\n    public void sendFatalErrorMessage(String openId, String title, String functionLocation, String errorCode, Date createTime, String remark) {\r\n        String appid = \"wx2e1a8193d3ed12fe\";\r\n        String access_token = this.getAccessToken();\r\n        Map data = new HashMap();\r\n        Map subMap = new HashMap();\r\n        subMap.put(\"value\", title);\r\n        data.put(\"first\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", functionLocation);\r\n        data.put(\"keyword1\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", errorCode);\r\n        data.put(\"keyword2\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", DateUtilsPlus.formatDate(createTime, \"yyyy-MM-dd HH:mm:ss\"));\r\n        data.put(\"keyword3\", subMap);\r\n        subMap = new HashMap();\r\n        subMap.put(\"value\", remark);\r\n        data.put(\"remark\", subMap);\r\n        Map paramsMap = new HashMap();\r\n        paramsMap.put(\"access_token\", access_token);\r\n        paramsMap.put(\"touser\", openId);\r\n        paramsMap.put(\"template_id\", \"sU2nDXMiZl1Jjm_5rLRqzD0OCWPVlSMNjN3ixbZU9rE\");\r\n        paramsMap.put(\"appid\", appid);\r\n        paramsMap.put(\"data\", data);\r\n        try {\r\n            HttpPost httpPost = new HttpPost(\"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token=\" + access_token);\r\n            httpPost.setEntity(new StringEntity(GsonUtils.toJson(paramsMap), HTTP.UTF_8));\r\n            HttpResponse httpResponse = new DefaultHttpClient().execute(httpPost);\r\n            Map<String, Object> map = GsonUtils.toMap(EntityUtils.toString(httpResponse.getEntity(), StandardCharsets.UTF_8));\r\n            if ((double) map.get(\"errcode\") != 0) {\r\n                log.debug(\"\\n\\n微信公众号-发送消息失败，errcode=\".concat(map.get(\"errcode\").toString()).concat(\"，errmsg=\").concat(map.get(\"errmsg\").toString()));\r\n            }\r\n        } catch (IOException e) {\r\n            e.printStackTrace();\r\n        }\r\n    }\r\n\r\n    private String getAccessToken() {\r\n        String appid = \"wxd28950054b3c01ff\";\r\n        String secret = \"d0054fc133b5dffae28050e33a5e1873\";\r\n        String access_token = \"\";\r\n        try {\r\n            HttpGet httpGet = new HttpGet(\"https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid=\" + appid + \"&secret=\" + secret);\r\n            HttpResponse httpResponseGetToken = new DefaultHttpClient().execute(httpGet);\r\n            Map<String, Object> map = GsonUtils.toMap(EntityUtils.toString(httpResponseGetToken.getEntity(), StandardCharsets.UTF_8));\r\n            if (map.get(\"access_token\") == null) {\r\n                log.debug(\"\\n\\n微信公众号-获取access_token失败，errcode=\".concat(map.get(\"errcode\").toString()).concat(\"，errmsg=\").concat(map.get(\"errmsg\").toString()));\r\n            }\r\n            access_token = (String) map.get(\"access_token\");\r\n        } catch (IOException e) {\r\n            e.printStackTrace();\r\n        }\r\n        return access_token;\r\n    }\r\n}\n@Slf4j\r\n@RestController\r\npublic class MemberTradeRecordFeignProvider implements MemberTradeRecordFeignApi {\r\n\r\n    @Autowired\r\n    private MemberTradeRecordService memberTradeRecordService;\r\n\r\n    public BasicResult insertSelective(MemberTradeRecord memberTradeRecord) {\r\n        log.debug(\"\\n\\n》》》 insertSelective - memberTradeRecord = \" + JSON.toJSONString(memberTradeRecord));\r\n        memberTradeRecordService.insertSelective(memberTradeRecord);\r\n        return BasicResult.success(memberTradeRecord.getId());\r\n    }\r\n}\n@Service\r\npublic class MemberTradeRecordServiceImpl implements MemberTradeRecordService {\r\n\r\n    @Autowired\r\n    private MemberTradeRecordMapper memberTradeRecordMapper;\r\n\r\n    public void insertSelective(MemberTradeRecord record) {\r\n        memberTradeRecordMapper.insertSelective(record);\r\n    }\r\n}\n@Service\r\npublic class MerchantBillingRecordServiceImpl implements MerchantBillingRecordService {\r\n\r\n    @Autowired\r\n    private MerchantBillingRecordMapper merchantBillingRecordMapper;\r\n\r\n    @Override\r\n    public void insertSelective(MerchantBillingRecord merchantBillingRecord) {\r\n        merchantBillingRecordMapper.insertSelective(merchantBillingRecord);\r\n    }\r\n}"
        }
    }

    # 提取原始代码和重构后的代码
    original_code = input_json["Input"][0]["Code before refactoring"]
    refactored_code = input_json["Output"]["Code after refactoring"]

    print(original_code)
    print(refactored_code)

    # 计算 CodeBLEU 分数
    # result = evaluate_code_with_bleu(original_code, refactored_code)
    # if result:
    #     print(f"CodeBLEU Score: {result}")


    # -------------------- Example usage --------------------
    # avg_bleu = evaluate_code_with_bleu_multi(original_code, refactored_code,
    #                                         target_annotations={"RestController", "Controller", "Service"},
    #                                         average_mode="matched_only")
    # print("Average CodeBLEU:", avg_bleu)