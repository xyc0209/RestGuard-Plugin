package com.evaluate.service;
import com.github.javaparser.*;
import com.github.javaparser.ast.body.*;
import com.github.javaparser.ast.expr.*;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.*;
import com.github.javaparser.ast.CompilationUnit;
import org.springframework.stereotype.Service;

@Service
public class VersionExtractorService {

    // Method: extract version numbers from a Java file
    public Set<String> extractVersionsFromJavaFile(String filePath) throws IOException {
        // Create a JavaParser instance
        FileInputStream in = new FileInputStream(new File(filePath));
        ParseResult<CompilationUnit> parseResult = new JavaParser().parse(in);
        CompilationUnit compilationUnit = parseResult.getResult().orElseThrow(() -> new IOException("Failed to parse Java file"));

        // Store all extracted version numbers
        Set<String> versions = new HashSet<>();

        // Find all classes
        List<ClassOrInterfaceDeclaration> classes = compilationUnit.findAll(ClassOrInterfaceDeclaration.class);

        // Traverse each method in the classes and look for version numbers in annotations
        for (ClassOrInterfaceDeclaration clazz : classes) {
            // Process class-level annotations (e.g., @RequestMapping)
            Optional<AnnotationExpr> classRequestMapping = clazz.getAnnotationByName("RequestMapping");
            classRequestMapping.ifPresent(annotation -> {
                // Extract version number (assuming it appears in the URL, e.g., /v1/, /v2/)
                extractVersionFromUrl(annotation.toString(), versions);
            });

            // Process method-level annotations in each class
            for (MethodDeclaration method : clazz.getMethods()) {
                // Find method-level annotations (e.g., @GetMapping, @PostMapping, etc.)
                method.getAnnotations().forEach(annotation -> {
                    if (annotation.getNameAsString().matches("GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping")) {
                        extractVersionFromUrl(annotation.toString(), versions);
                    }
                });
            }
        }
        return versions;
    }

    // Extract version numbers from the URL
    private void extractVersionFromUrl(String annotationText, Set<String> versions) {
        // Regex to match version numbers in URLs, such as /v1/, /v2/, /v1.1/, /v1.1.1/, supporting both uppercase and lowercase 'v'
        String regex = "/[vV]\\d+(\\.\\d+)*";

        java.util.regex.Pattern pattern = java.util.regex.Pattern.compile(regex);
        java.util.regex.Matcher matcher = pattern.matcher(annotationText);

        while (matcher.find()) {
            // Add the version number
            versions.add(matcher.group());
        }
    }
}