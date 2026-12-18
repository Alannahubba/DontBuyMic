@echo off
setlocal
set APP_HOME=%~dp0
set JAR=%APP_HOME%gradle\wrapper\gradle-wrapper.jar
if not exist "%JAR%" (
  echo gradle-wrapper.jar is missing. Run bootstrap-wrapper.ps1 first.
  exit /b 1
)
if defined JAVA_HOME (
  "%JAVA_HOME%\bin\java.exe" -classpath "%JAR%" org.gradle.wrapper.GradleWrapperMain %*
) else (
  java -classpath "%JAR%" org.gradle.wrapper.GradleWrapperMain %*
)
set RESULT=%ERRORLEVEL%
exit /b %RESULT%
endlocal
