plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The key Glen's own copies are signed with is never in here: this repo is public. Without one, each build gets a throwaway key.
val keyFile: String? = System.getenv("TABLET_KEY_FILE")

android {
    namespace = "live.zerofive.tablet"
    compileSdk = 36
    defaultConfig {
        applicationId = "live.zerofive.tablet"
        minSdk = 29
        targetSdk = 35
        versionCode = System.getenv("GITHUB_RUN_NUMBER")?.toInt() ?: 1
        versionName = "0.1.0"
    }
    signingConfigs {
        if (keyFile != null) create("ours") {
            storeFile = file(keyFile)
            storePassword = System.getenv("TABLET_KEY_PASSWORD")
            keyAlias = "tablet"
            keyPassword = System.getenv("TABLET_KEY_PASSWORD")
        }
    }
    buildTypes {
        release { signingConfig = signingConfigs.getByName(if (keyFile != null) "ours" else "debug") }
    }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    lint { warningsAsErrors = false; abortOnError = true }
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }
