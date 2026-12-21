import java.io.FileInputStream
import java.util.Properties

plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Release signing (free: a self-made keystore, no Play Console). The keystore and its
// password never live in the repo. Lookup order for key.properties:
//   1. $IO_ANDROID_KEY_PROPERTIES
//   2. phone/android/key.properties (gitignored)
//   3. ~/.config/io/android/key.properties
// None found => release falls back to the debug key, so CI and other machines still build.
val keyPropertiesFile: File? = listOfNotNull(
    System.getenv("IO_ANDROID_KEY_PROPERTIES")?.let { file(it) },
    rootProject.file("key.properties"),
    File(System.getProperty("user.home"), ".config/io/android/key.properties"),
).firstOrNull { it.isFile }
val keyProperties = Properties().apply {
    keyPropertiesFile?.let { f -> FileInputStream(f).use { load(it) } }
}

android {
    namespace = "com.io_assistant.io_phone"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.io_assistant.io_phone"
        // versionName/versionCode come from pubspec.yaml `version: X.Y.Z+N`
        // (N = versionCode; bump it for every build you install over an older one).
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        if (keyPropertiesFile != null) {
            create("release") {
                keyAlias = keyProperties.getProperty("keyAlias")
                keyPassword = keyProperties.getProperty("keyPassword")
                storeFile = file(keyProperties.getProperty("storeFile"))
                storePassword = keyProperties.getProperty("storePassword")
            }
        }
    }

    buildTypes {
        release {
            signingConfig = if (keyPropertiesFile != null) {
                signingConfigs.getByName("release")
            } else {
                logger.warn("IO: no key.properties found, release build is signed with the DEBUG key")
                signingConfigs.getByName("debug")
            }
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
