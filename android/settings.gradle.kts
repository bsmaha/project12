pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositories { google(); mavenCentral() }
}
rootProject.name = "project12-companion"
includeBuild("core") // platform-free logic, testable without the Android SDK
include(":app")
