# Calculadora do Simples Nacional (perfil offline). O código vem do repositório
# calculadora-rtc-simples-nacional, numa revisão fixa; o banco é o mesmo da calculadora do regime regular,
# gerado aqui pelo Flyway deste repositório. Contexto: raiz deste repositório.
FROM maven:3.9-eclipse-temurin-21 AS banco
WORKDIR /src
COPY pom.xml ./
COPY flyway flyway
RUN mkdir -p calculadora/db \
 && mvn -B -q flyway:migrate -Dflyway.configFiles=./flyway/flyway-pro.conf

FROM maven:3.9-eclipse-temurin-21 AS build
ARG SIMPLES_REPO=https://github.com/gladsonunifor14/calculadora-rtc-simples-nacional.git
ARG SIMPLES_REF=c5b0f01c8351c3f0d0795cc617b29d233e9f98df
WORKDIR /src
RUN git init -q . && git remote add origin "$SIMPLES_REPO" \
 && git fetch -q --depth 1 origin "$SIMPLES_REF" && git checkout -q FETCH_HEAD \
 && mvn -B -q -DskipTests package

FROM eclipse-temurin:21-jre
WORKDIR /app
RUN useradd --system --uid 10001 calculadora
COPY --from=build /src/target/api-simples-nacional.jar app.jar
COPY --from=banco /src/calculadora/db calculadora/db
USER calculadora
ENV JAVA_TOOL_OPTIONS="-Xmx256m -Xss512k -XX:MaxMetaspaceSize=160m -XX:+UseSerialGC -XX:TieredStopAtLevel=1"
EXPOSE 8082
CMD ["java", "-Dspring.profiles.active=offline", "-jar", "app.jar"]
