package com.evaluate.controller;

import com.evaluate.dto.LintingRequest;
import com.evaluate.service.LintScoreService;
import com.evaluate.service.VersionExtractorService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.io.IOException;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;


@RestController
@RequestMapping("/api/v1/evaluation")
public class EvaluateController {
    @Autowired
    VersionExtractorService versionExtractorService;
    @Autowired
    LintScoreService lintScoreService;


    @GetMapping("/test")
    public String report(){
        return "success";
    }

    @GetMapping("/versions")
    public Set<String> extractVersions(@RequestParam String filePath) {
        try {
            // Call the service layer method to extract version numbers
            System.out.println("execute");
            return versionExtractorService.extractVersionsFromJavaFile(filePath);
        } catch (IOException e) {
            e.printStackTrace();
            return null;
        }
    }

    @PostMapping("/linting-score")
    public Map<String, Double> calculateLintingScore(@RequestBody LintingRequest request) {
        try {
            // Get code snippets
            String originalCode = request.getOriginalCode();
            String refactoredCode = request.getRefactoredCode();
            double originalScore = lintScoreService.computeLintScoreFlexible(originalCode);
            double refactoredScore = lintScoreService.computeLintScoreFlexible(refactoredCode);

            // Return both scores in a map as a JSON object
            Map<String, Double> scores = new HashMap<>();
            scores.put("originalScore", originalScore);
            scores.put("refactoredScore", refactoredScore);
            return scores;
        } catch (Exception e) {
            e.printStackTrace();
            return null;
        }
    }
}