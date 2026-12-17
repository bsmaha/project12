plugins {
    id("com.android.application")
    kotlin("android")
}

android {
    namespace = "com.project12.companion"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.project12.companion"
        minSdk = 28 // Health Connect itself needs Android 9 (API 28) or newer
        targetSdk = 36
        versionCode = 5
        versionName = "0.2.3"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }
}

dependencies {
    implementation("com.project12.companion:core")
    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.activity:activity-ktx:1.13.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.11.1")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
}
