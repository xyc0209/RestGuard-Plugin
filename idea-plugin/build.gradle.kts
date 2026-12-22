import org.jetbrains.intellij.platform.gradle.TestFrameworkType

plugins {
    kotlin("jvm") version "2.2.20"
    id("org.jetbrains.intellij.platform") version "2.20.1"
}

group = "org.restguard"
version = "1.0.0"

repositories { mavenCentral(); intellijPlatform { defaultRepositories() } }

dependencies {
    intellijPlatform {
        val ideaHome = providers.gradleProperty("restguard.ideaHome")
            .orElse(providers.environmentVariable("RESTGUARD_IDEA_HOME"))
            .orNull
        if (ideaHome.isNullOrBlank()) {
            intellijIdeaCommunity("2025.3.4")
        } else {
            local(ideaHome)
        }
        bundledPlugin("com.intellij.java")
        testFramework(TestFrameworkType.Bundled)
    }
    testImplementation(kotlin("test-junit"))
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.opentest4j:opentest4j:1.3.0")
}

kotlin { jvmToolchain(21) }

intellijPlatform {
    buildSearchableOptions = false
    pluginConfiguration {
        name = "RestGuard"
        version = project.version.toString()
        ideaVersion { sinceBuild = "253" }
    }
}

