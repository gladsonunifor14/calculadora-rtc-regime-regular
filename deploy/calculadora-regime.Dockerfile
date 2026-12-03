# Calculadora do regime regular (perfil offline), com o banco SQLite gerado pelo Flyway no build.
# Contexto: raiz do repositório.
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml ./
COPY flyway flyway
COPY src src
RUN mkdir -p calculadora/db \
 && mvn -B -q flyway:migrate -Dflyway.configFiles=./flyway/flyway-pro.conf \
 && mvn -B -q -DskipTests package

FROM eclipse-temurin:21-jre
WORKDIR /app
RUN useradd --system --uid 10001 calculadora
COPY --from=build /src/target/api-regime-geral.jar app.jar
COPY --from=build /src/calculadora/db calculadora/db
USER calculadora
# Cabe numa instância de 512 MB (medido: ~400 MB de RSS com estes limites).
ENV JAVA_TOOL_OPTIONS="-Xmx256m -Xss512k -XX:MaxMetaspaceSize=160m -XX:+UseSerialGC -XX:TieredStopAtLevel=1"
EXPOSE 8080
CMD ["java", "-Dspring.profiles.active=offline", "-jar", "app.jar"]
