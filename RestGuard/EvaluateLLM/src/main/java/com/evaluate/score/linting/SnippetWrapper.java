package com.evaluate.score.linting;

import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;


public final class SnippetWrapper {

    private SnippetWrapper() {}

    /** Result wrapper: source code + suggested file name (must use this file name when running Checkstyle) */
    public static final class Wrapped {
        public final String source;
        public final String suggestedFileName;
        public Wrapped(String source, String suggestedFileName) {
            this.source = source;
            this.suggestedFileName = suggestedFileName;
        }
    }

    private static int findMethodStart(String snippet) {
        String[] annotations = {"@RequestMapping", "@GetMapping", "@PostMapping", "@PutMapping", "@DeleteMapping", "@PatchMapping"};
        int lastIndex = -1;

        for (String annotation : annotations) {
            int index = snippet.indexOf(annotation);
            while (index != -1) {
                lastIndex = index;
                index = snippet.indexOf(annotation, index + 1);
            }
        }

        return lastIndex;
    }

    /** Main entry: wrap a method snippet into a complete Controller source for Checkstyle, and auto-fill undefined service/xxx variables */
    public static Wrapped wrapMethodAsController(String snippet) {
        String className = "TempController" + randomHex8();
        String method = (snippet == null ? "" : snippet.trim());
        boolean isClass = false;

        if (method.contains("public class")) {
            isClass = true;
            int methodStartIndex = findMethodStart(method);
            if (methodStartIndex != -1) {
                method = method.substring(methodStartIndex);
            }
        }

        System.out.println("------------");
        System.out.println(method);

        if (!method.startsWith("/**")) {
            method = "/**\n"
                    + " * API method.\n"
                    + " */\n"
                    + method;
        }

        checkMethodName(method);

        Set<String> params = extractMethodParams(method);
        Set<String> locals = extractLocalVars(method);
        Set<String> receivers = extractDotCallReceivers(method);

        Set<String> missingFields = new LinkedHashSet<>(receivers);
        missingFields.removeAll(params);
        missingFields.removeAll(locals);
        missingFields.removeAll(Arrays.asList("this", "super"));

        String imports =
                "import org.springframework.http.ResponseEntity;\n" +
                        "import org.springframework.web.bind.annotation.DeleteMapping;\n" +
                        "import org.springframework.web.bind.annotation.GetMapping;\n" +
                        "import org.springframework.web.bind.annotation.PatchMapping;\n" +
                        "import org.springframework.web.bind.annotation.PathVariable;\n" +
                        "import org.springframework.web.bind.annotation.PostMapping;\n" +
                        "import org.springframework.web.bind.annotation.PutMapping;\n" +
                        "import org.springframework.web.bind.annotation.RequestBody;\n" +
                        "import org.springframework.web.bind.annotation.RequestHeader;\n" +
                        "import org.springframework.web.bind.annotation.RequestMapping;\n" +
                        "import org.springframework.web.bind.annotation.RequestParam;\n" +
                        "import org.springframework.web.bind.annotation.RestController;\n";

        StringBuilder sb = new StringBuilder(4096);
        sb.append(imports).append('\n');

        sb.append("/**\n")
                .append(" * Temp controller wrapper used only for linting a single method snippet.\n")
                .append(" */\n");
        sb.append("@RestController\n");
        sb.append("@RequestMapping(\"/api/temp\")\n");
        sb.append("public class ").append(className).append(" {\n\n");

        Map<String, String> varTypeMap = new LinkedHashMap<>();
        for (String var : missingFields) {
            String type = inferTypeName(var);
            varTypeMap.put(var, type);
            sb.append("    private final ").append(type).append(' ').append(var)
                    .append(" = new ").append(type).append("();\n");
        }
        if (!varTypeMap.isEmpty()) sb.append('\n');

        sb.append(indentBlock(method, "    ")).append('\n');

        if (!varTypeMap.isEmpty()) {
            sb.append('\n');
            for (String type : new LinkedHashSet<>(varTypeMap.values())) {
                sb.append("    private static class ").append(type).append(" {}\n");
            }
        }
        if (!isClass)
            sb.append("}\n");

        return new Wrapped(sb.toString(), className + ".java");
    }

    private static String randomHex8() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 8);
    }

    public static boolean checkMethodName(String method) {
        System.out.println("execute checkMethodName");
        String[] parts = method.split("\\s+");
        System.out.println("LENGTH"+parts.length);
        String methodName = null;

        for (int i = 0; i < parts.length; i++) {
            System.out.println("parts:" +parts);
            if (parts[i].contains("(") && !parts[i].startsWith("@")) {
                int indexOfParen = parts[i].indexOf("(");
                if (indexOfParen != -1) {
                    methodName = parts[i].substring(0, indexOfParen);
                    break;
                }
            }
        }

        if (methodName != null) {
            System.out.println("Method name found: " + methodName);

            if (!isLowerCamel(methodName)) {
                System.out.println("Warning: Method name '" + methodName + "' does not follow camelCase convention.");
                return false;
            }
        } else {
            System.out.println("No method name found in the given snippet.");
        }
        return true;
    }

    /** Extract method parameter names: match "Type name" inside parentheses, supporting annotations and generics */
    private static Set<String> extractMethodParams(String method) {
        Set<String> names = new LinkedHashSet<>();
        Matcher mHead = Pattern.compile("\\(([^)]*)\\)").matcher(method);
        if (mHead.find()) {
            String paramsSeg = mHead.group(1);
            for (String seg : paramsSeg.split(",")) {
                String s = seg.trim();
                if (s.isEmpty()) continue;
                s = s.replaceAll("@[A-Za-z_][\\w.]*\\s*(\\([^)]*\\))?\\s*", " ");
                s = s.replaceAll("<[^>]*>", " ");
                Matcher last = Pattern.compile("([A-Za-z_][A-Za-z0-9_]*)\\s*$").matcher(s);
                if (last.find()) {
                    String name = last.group(1);
                    if (isLowerCamel(name)) names.add(name);
                }
            }
        }
        return names;
    }

    /** Extract local variables: match "Type name = ..." or "Type name;" and foreach "Type name : ..." */
    private static Set<String> extractLocalVars(String method) {
        Set<String> names = new LinkedHashSet<>();
        String body = method.replaceAll("\"([^\"\\\\]|\\\\.)*\"", "\"s\"");
        Matcher decl = Pattern.compile("\\b([A-Za-z_][A-Za-z0-9_<>,.?\\[\\]]*)\\s+([a-z][A-Za-z0-9_]*)\\s*(=|;)").matcher(body);
        while (decl.find()) names.add(decl.group(2));
        Matcher foreach = Pattern.compile("for\\s*\\(\\s*[A-Za-z_][A-Za-z0-9_<>,.?\\[\\]]*\\s+([a-z][A-Za-z0-9_]*)\\s*:").matcher(body);
        while (foreach.find()) names.add(foreach.group(1));
        return names;
    }

    /** Extract receiver variables in dot calls: match "foo.bar(" and extract foo (lowercase start) */
    private static Set<String> extractDotCallReceivers(String method) {
        Set<String> names = new LinkedHashSet<>();
        String code = method.replaceAll("\"([^\"\\\\]|\\\\.)*\"", "\"s\"");
        Matcher m = Pattern.compile("\\b([a-z][A-Za-z0-9_]*)\\s*\\.(?=[A-Za-z_])").matcher(code);
        while (m.find()) {
            String var = m.group(1);
            if (!"this".equals(var) && !"super".equals(var)) names.add(var);
        }
        return names;
    }

    /** Infer type name from variable name: prioritize common suffixes (Service/Client/Repository/Manager/Dao/Gateway) */
    private static String inferTypeName(String var) {
        String base = toUpperCamel(var);
        List<String> suffixes = Arrays.asList("Service", "Client", "Repository", "Manager", "Dao", "Gateway");
        for (String s : suffixes) if (base.endsWith(s)) return base;
        for (String s : suffixes) if (base.toLowerCase().contains(s.toLowerCase()))
            return toUpperCamel(stripSuffixLike(base, s)) + s;
        return base.endsWith("Service") ? base : base + "Service";
    }

    private static String stripSuffixLike(String base, String suffix) {
        String low = base.toLowerCase(), suf = suffix.toLowerCase();
        int i = low.lastIndexOf(suf);
        return i >= 0 ? base.substring(0, i) : base;
    }

    private static boolean isLowerCamel(String s) {
        return s != null && s.matches("^[a-z]+[A-Za-z0-9]*$");
    }

    private static String toUpperCamel(String s) {
        if (s == null || s.isEmpty()) return "X";
        String[] parts = s.split("_");
        StringBuilder b = new StringBuilder();
        for (String p : parts) {
            if (p.isEmpty()) continue;
            b.append(Character.toUpperCase(p.charAt(0)));
            if (p.length() > 1) b.append(p.substring(1));
        }
        return b.toString();
    }

    /** Multi-line indentation: use 4 spaces (Java 8 compatible) */
    private static String indentBlock(String block, String indent) {
        String[] lines = block.replace("\r\n", "\n").split("\n", -1);
        StringBuilder out = new StringBuilder(block.length() + lines.length * indent.length());
        for (String line : lines) {
            if (line.trim().isEmpty()) {
                out.append('\n');
            } else {
                out.append(indent).append(line).append('\n');
            }
        }
        return out.toString();
    }

    public static void main(String[] args) {
        String snippet =
                "@GetMapping(\"/users/{id}\")\n" +
                        "public ResponseEntity<String> get_user_nam(@PathVariable(\"id\") Long id ) {\n" +
                        "    String username = userService.findUserNameById(id);\n" +
                        "    auditClient.record(id);\n" +
                        "    return ResponseEntity.ok(username);\n" +
                        "}";

        SnippetWrapper.Wrapped wrapped = SnippetWrapper.wrapMethodAsController(snippet);

        CheckstyleRunner.LintSummary sum = CheckstyleRunner.lint(wrapped.source, wrapped.suggestedFileName);
        System.out.println("Total violations: " + sum.total);
        sum.violations.forEach(System.out::println);
        System.out.println("Score(100 - 0.5*INFO - 1*WARN - 3*ERR): " +
                sum.score(100, 0.5, 1.0, 3.0));
    }
}