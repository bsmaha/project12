plugins {
    kotlin("jvm") version "2.5.0"
}

group = "com.project12.companion"
version = "0.1.0"

repositories { mavenCentral() }

// Bytecode for Java 17 (what Android's toolchain consumes), built with whatever JDK runs Gradle.
java { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

dependencies {
    // Android ships org.json in the platform, so the app gets it for free; plain JVM builds and tests need the jar.
    compileOnly("org.json:json:20261213")
    testImplementation("org.json:json:20261213")
    testImplementation(kotlin("test-junit"))
}
