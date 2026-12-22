package com.evaluate.service;


import com.evaluate.score.linting.CheckstyleRunner;
import com.evaluate.score.linting.SnippetWrapper;
import org.springframework.stereotype.Service;

import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;


/**
 * Lint scoring service: input a method snippet -> wrap it as a temporary Controller ->
 * run Checkstyle -> return a score between 0 and 100
 * Dependencies: SnippetWrapper (the integrated version provided earlier) &
 * CheckstyleRunner (already configured to use 4-space indentation)
 */
@Service
public class LintScoreService {

    // Configurable weights: how many points to deduct for info, warning, and error
    private final double baseScore;
    private final double perInfoPenalty;
    private final double perWarnPenalty;
    private final double perErrPenalty;

    public LintScoreService() {
        this(100.0, 0.5, 1.0, 3.0);
    }

    public LintScoreService(double baseScore, double perInfoPenalty, double perWarnPenalty, double perErrPenalty) {
        this.baseScore = baseScore;
        this.perInfoPenalty = perInfoPenalty;
        this.perWarnPenalty = perWarnPenalty;
        this.perErrPenalty = perErrPenalty;
    }

    /**
     * Compute the lint score of a snippet (0~100, higher is better)
     * @param controllerMethodSnippet a snippet containing only one API method (annotations allowed)
     * @return score in [0,100]
     */
    public double computeLintScore(String controllerMethodSnippet) {
        System.out.println("controllerMethodSnippet"+controllerMethodSnippet);
        SnippetWrapper.Wrapped wrapped = SnippetWrapper.wrapMethodAsController(controllerMethodSnippet);

        CheckstyleRunner.LintSummary summary =
                CheckstyleRunner.lint(wrapped.source, wrapped.suggestedFileName);
        System.out.println("Total violations: " + summary.total);
        summary.violations.forEach(System.out::println);

        double score = summary.score(baseScore, perInfoPenalty, perWarnPenalty, perErrPenalty);

        if (score < 0) score = 0;
        if (score > baseScore) score = baseScore;
        return score;
    }

    /**
     * New entry point: automatically supports two input types
     * - If it contains top-level types (class/interface/enum/@interface):
     *   split each type, lint them separately, and take the average
     * - Otherwise: use the original method-snippet wrapping logic
     */
    public double computeLintScoreFlexible(String snippetOrMultiClassCode) {

        System.out.println("=========== LintScoreService START ===========");

        String code = snippetOrMultiClassCode == null ? "" : snippetOrMultiClassCode.trim();
        System.out.println("Input length = " + code.length());

        if (code.isEmpty()) {
            System.out.println("Input is empty.");
            System.out.println("==============================================");
            return 0.0;
        }

        System.out.println("Trying extractAnnotatedUnits...");
        List<SourceUnit> units = extractAnnotatedUnits(code);
        System.out.println("Annotated units found = " + units.size());

        if (units.isEmpty()) {

            System.out.println("No annotated units found.");

            if (!containsTopLevelTypeDecl(code)) {
                System.out.println("Detected: METHOD snippet (no top-level type).");
                double score = computeLintScore(code);
                System.out.println("Method snippet score = " + score);
                System.out.println("=========== LintScoreService END ===========");
                return score;
            }

            System.out.println("Fallback to splitTopLevelTypes...");
            units = splitTopLevelTypes(code);
            System.out.println("Split units found = " + units.size());

            if (units.isEmpty()) {
                double score = computeLintScore(code);
                System.out.println("Fallback method score = " + score);
                System.out.println("=========== LintScoreService END ===========");
                return score;
            }
        }

        List<String> unitNames = new ArrayList<>();
        List<Double> unitScores = new ArrayList<>();
        List<Integer> unitViolations = new ArrayList<>();

        double sum = 0.0;
        int cnt = 0;

        System.out.println("Start linting units...");
        for (SourceUnit u : units) {

            System.out.println("--------------------------------------------");
            System.out.println("Linting unit: " + u.fileName);

            CheckstyleRunner.LintSummary summary =
                    CheckstyleRunner.lint(u.source, u.fileName);

            double score = summary.score(baseScore, perInfoPenalty, perWarnPenalty, perErrPenalty);
            score = clamp(score, 0.0, baseScore);

            unitNames.add(u.fileName);
            unitScores.add(score);
            unitViolations.add(summary.total);

            System.out.println("Violations = " + summary.total);
            System.out.println("Unit score = " + score);

            sum += score;
            cnt++;
        }

        double avg = cnt == 0 ? 0.0 : sum / cnt;

        System.out.println("============================================");
        System.out.println("Summary of Units:");
        for (int i = 0; i < unitNames.size(); i++) {
            System.out.println(
                    "Unit " + (i + 1)
                            + " | Name = " + unitNames.get(i)
                            + " | Violations = " + unitViolations.get(i)
                            + " | Score = " + unitScores.get(i)
            );
        }

        System.out.println("--------------------------------------------");
        System.out.println("Final average score = " + avg);
        System.out.println("Total units counted = " + cnt);
        System.out.println("=========== LintScoreService END ===========");

        return avg;
    }

    private static final class SourceUnit {
        final String source;
        final String fileName;
        SourceUnit(String source, String fileName) {
            this.source = source;
            this.fileName = fileName;
        }
    }

    /**
     * Roughly determine whether the input contains top-level type declaration keywords
     * (class/interface/enum/@interface)
     */
    private static boolean containsTopLevelTypeDecl(String code) {
        String s = stripStringsAndComments(normalizeNewlines(code));
        Pattern p = Pattern.compile("\\b(class|interface|enum)\\s+[A-Za-z_][A-Za-z0-9_]*\\b|@interface\\s+[A-Za-z_][A-Za-z0-9_]*\\b");
        return p.matcher(s).find();
    }

    /**
     * Split the input into multiple top-level types (one file per type),
     * and prepend each file with its header (package/import)
     */
    private static List<SourceUnit> splitTopLevelTypes(String code) {
        String original = normalizeNewlines(code);

        String header = extractHeader(original);
        String body = original.substring(header.length());

        String scan = stripStringsAndComments(body);

        List<Integer> starts = findTypeDeclStarts(scan);
        if (starts.isEmpty()) return Collections.emptyList();

        List<SourceUnit> units = new ArrayList<>();

        for (int i = 0; i < starts.size(); i++) {
            int start = starts.get(i);

            int adjustedStart = rewindToIncludeLeadingAnnotations(body, start);

            int typeEnd = findTypeBlockEnd(body, adjustedStart);
            if (typeEnd <= adjustedStart) continue;

            String typeSrc = body.substring(adjustedStart, typeEnd).trim();

            String fullSrc = (header + typeSrc).trim() + "\n";

            String fileName = inferFileName(typeSrc);
            units.add(new SourceUnit(fullSrc, fileName));
        }

        return units;
    }

    /**
     * Extract the header: package + imports
     * Be conservative to avoid swallowing comments/annotations before the class
     */
    private static String extractHeader(String code) {
        String s = normalizeNewlines(code);
        int idx = 0;

        Matcher mp = Pattern.compile("^\\s*package\\s+[^;]+;\\s*\\n", Pattern.MULTILINE).matcher(s);
        if (mp.find() && mp.start() == 0) idx = mp.end();

        Matcher mi = Pattern.compile("(\\s*import\\s+[^;]+;\\s*\\n)+", Pattern.MULTILINE).matcher(s);
        mi.region(idx, s.length());
        if (mi.lookingAt()) idx = mi.end();

        return s.substring(0, idx);
    }

    /**
     * Find type declaration start positions in scan
     * (class/interface/enum/@interface)
     */
    private static List<Integer> findTypeDeclStarts(String scan) {
        List<Integer> starts = new ArrayList<>();
        Pattern p = Pattern.compile("(^|\\n)\\s*(public\\s+)?(class|interface|enum)\\s+[A-Za-z_][A-Za-z0-9_]*\\b|(^|\\n)\\s*(public\\s+)?@interface\\s+[A-Za-z_][A-Za-z0-9_]*\\b");
        Matcher m = p.matcher(scan);
        while (m.find()) {
            int pos = m.start();
            if (pos < scan.length() && scan.charAt(pos) == '\n') pos++;
            starts.add(pos);
        }
        return starts;
    }

    /**
     * Key enhancement: rewind upward from the class start to include adjacent
     * annotations/Javadoc/block comments.
     * Handles cases without blank-line separation, e.g.:
     *   }
     *   @Service
     *   public class A { ... }
     */
    private static int rewindToIncludeLeadingAnnotations(String body, int start) {
        int i = Math.max(0, start);

        int lineStart = body.lastIndexOf('\n', i - 1);
        lineStart = (lineStart < 0) ? 0 : lineStart + 1;

        int pos = lineStart;

        while (pos > 0) {
            int prevLineEnd = pos - 1;
            int prevLineStart = body.lastIndexOf('\n', prevLineEnd - 1);
            prevLineStart = (prevLineStart < 0) ? 0 : prevLineStart + 1;

            String prevLine = body.substring(prevLineStart, prevLineEnd).trim();

            if (prevLine.isEmpty()) break;

            if (prevLine.startsWith("@")
                    || prevLine.startsWith("/**")
                    || prevLine.startsWith("/*")
                    || prevLine.startsWith("*")
                    || prevLine.startsWith("*/")
                    || prevLine.startsWith("@SuppressWarnings")) {
                pos = prevLineStart;
                continue;
            }

            break;
        }

        return pos;
    }

    /**
     * Starting from start, find the end position of the type block by matching
     * the outermost { ... } pair.
     * Performs simple string handling to avoid interference from braces inside strings.
     */
    private static int findTypeBlockEnd(String body, int start) {
        int brace = body.indexOf('{', start);
        if (brace < 0) return -1;

        int depth = 0;
        boolean inStr = false;
        char strCh = 0;

        for (int k = brace; k < body.length(); k++) {
            char c = body.charAt(k);

            if (inStr) {
                if (c == '\\') {
                    k++;
                    continue;
                }
                if (c == strCh) inStr = false;
                continue;
            } else {
                if (c == '"' || c == '\'') {
                    inStr = true;
                    strCh = c;
                    continue;
                }
            }

            if (c == '{') depth++;
            else if (c == '}') {
                depth--;
                if (depth == 0) {
                    return k + 1;
                }
            }
        }
        return -1;
    }

    /**
     * Infer file name: prefer public type name; otherwise use the first type name found
     */
    private static String inferFileName(String typeSrc) {
        String s = stripStringsAndComments(typeSrc);

        Matcher pub = Pattern.compile("\\bpublic\\s+(class|interface|enum|@interface)\\s+([A-Za-z_][A-Za-z0-9_]*)\\b").matcher(s);
        if (pub.find()) return pub.group(2) + ".java";

        Matcher any = Pattern.compile("\\b(class|interface|enum)\\s+([A-Za-z_][A-Za-z0-9_]*)\\b|@interface\\s+([A-Za-z_][A-Za-z0-9_]*)\\b").matcher(s);
        if (any.find()) {
            String name = any.group(2) != null ? any.group(2) : any.group(3);
            if (name != null) return name + ".java";
        }
        return "TempType.java";
    }

    /**
     * Remove comments and strings for easier keyword matching (lightweight version)
     */
    private static String stripStringsAndComments(String code) {
        String s = normalizeNewlines(code);

        s = s.replaceAll("(?s)/\\*.*?\\*/", " ");

        s = s.replaceAll("(?m)//.*?$", " ");

        s = s.replaceAll("(?s)\"(\\\\.|[^\"\\\\])*\"", "\"s\"");

        s = s.replaceAll("(?s)'(\\\\.|[^'\\\\])*'", "'c'");

        return s;
    }

    private static double clamp(double v, double lo, double hi) {
        return Math.max(lo, Math.min(hi, v));
    }

    // Extract only top-level classes annotated with @Controller/@RestController/@Service
    private static List<SourceUnit> extractAnnotatedUnits(String code) {
        String original = normalizeNewlines(code);
        String header = extractHeader(original);
        String body = original.substring(header.length());

        Pattern anchor = Pattern.compile("(?m)^\\s*@(RestController|Controller|Service)\\b");

        Matcher m = anchor.matcher(body);
        List<SourceUnit> units = new ArrayList<>();
        Set<Integer> usedStarts = new HashSet<>();

        while (m.find()) {
            int annPos = m.start();

            int typePos = findNextTypeDeclPos(body, annPos);
            if (typePos < 0) continue;

            int adjustedStart = rewindToIncludeLeadingAnnotations(body, typePos);

            if (!usedStarts.add(adjustedStart)) continue;

            int typeEnd = findTypeBlockEnd(body, adjustedStart);
            if (typeEnd <= adjustedStart) continue;

            String typeSrc = body.substring(adjustedStart, typeEnd).trim();
            String fullSrc = (header + typeSrc).trim() + "\n";
            String fileName = inferFileName(typeSrc);

            units.add(new SourceUnit(fullSrc, fileName));
        }

        return units;
    }

    private static int findNextTypeDeclPos(String body, int from) {
        Pattern p = Pattern.compile("(?s)\\b(class|interface|enum)\\s+[A-Za-z_][A-Za-z0-9_]*\\b|\\b@interface\\s+[A-Za-z_][A-Za-z0-9_]*\\b");
        Matcher mm = p.matcher(body);
        mm.region(from, body.length());
        if (mm.find()) return mm.start();
        return -1;
    }

    private static String normalizeNewlines(String s) {
        return s.replace("\r\n", "\n");
    }

    public static void main(String[] args) {
        LintScoreService svc = new LintScoreService();
        String snippet = "@RestController\r\n@RequestMapping(\"/user\")\r\n@Tag(name = \"用户接口\", description = \"用户接口\")\r\npublic class UserController {\r\n\r\n    @Autowired\r\n    private UserService userService;\r\n\r\n    @PutMapping(\"/update\")\r\n    @Operation(summary = \"更新用户信息\", description = \"更新用户信息\")\r\n    public ResponseEntity<Void> update(@RequestBody UserUpdateDTO userUpdateDTO) throws Exception {\r\n        Long userId = SecurityContextUtils.getUserId();\r\n        userUpdateDTO.setUserId(userId);\r\n        userService.update(userUpdateDTO);\r\n        return ResponseEntity.success();\r\n    }\r\n}\n\n@Service\r\npublic class UserServiceImpl extends ServiceImpl<UserMapper, User> implements UserService {\r\n\r\n    @Autowired\r\n    private UserMapper userMapper;\r\n\r\n    @Autowired\r\n    private AuthAccountFeign authAccountFeign;\r\n\r\n    @Override\r\n    @CacheEvict(cacheNames = CacheNames.USERINFO_CACHE_NAME, key = \"#userUpdateDTO.userId\")\r\n    @GlobalTransactional(rollbackFor = Exception.class)\r\n    public void update(UserUpdateDTO userUpdateDTO) throws Exception {\r\n        User user = ConvertUtils.convertProperties(userUpdateDTO, User.class);\r\n        userMapper.updateById(user);\r\n        if (!ObjectUtils.isEmpty(userUpdateDTO.getEmail()) || !ObjectUtils.isEmpty(userUpdateDTO.getState())) {\r\n            AuthAccountBO authAccountBO = ConvertUtils.convertProperties(userUpdateDTO, AuthAccountBO.class);\r\n            if (!authAccountFeign.update(authAccountBO).responseSuccess()) {\r\n                throw new YougouException(ResponseCodeEnum.SERVER_ERROR_00001);\r\n            }\r\n        }\r\n    }\r\n}\n@Hidden\r\n@RestController\r\npublic class AuthAccountFeignController implements AuthAccountFeign {\r\n\r\n    @Autowired\r\n    private AuthAccountService authAccountService;\r\n\r\n    @Override\r\n    public ResponseEntity<Void> update(AuthAccountBO authAccountBO) throws Exception {\r\n        AuthAccountDTO authAccountDTO = ConvertUtils.convertProperties(authAccountBO, AuthAccountDTO.class);\r\n        authAccountService.update(authAccountDTO);\r\n        return ResponseEntity.success();\r\n    }\r\n}\n@Service\r\npublic class AuthAccountServiceImpl extends ServiceImpl<AuthAccountMapper, AuthAccount> implements AuthAccountService {\r\n\r\n    @Autowired\r\n    private AuthAccountMapper authAccountMapper;\r\n\r\n    @Override\r\n    public void update(AuthAccountDTO authAccountDTO) {\r\n        AuthAccount authAccount = ConvertUtils.convertProperties(authAccountDTO, AuthAccount.class);\r\n        authAccountMapper.updateById(authAccount);\r\n    }\r\n}";

        double score = svc.computeLintScoreFlexible(snippet);
        System.out.println("Lint score = " + score);

    }
}