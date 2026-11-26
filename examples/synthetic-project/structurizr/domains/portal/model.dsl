        patient = person "Пациент" "Записывается к врачу"
        zorblaxPortal = softwareSystem "ZorblaxPortal" "Портал Zorblax Clinic. Поддержка: support@zorblax-clinic.example, телефон +7 (495) 123-45-67, сервер 10.77.0.5" {
            // Намеренно подложенные вымышленные данные для демонстрации scan, guard и маскирования:
            // wiki: https://wiki.corp.example/zorblax
            // db_password=Qq7-Synthetic-Pa55
            frontend = container "Frontend" "Веб-интерфейс записи к врачу" "React"
            backend = container "Backend" "API записи к врачу" "Java"
        }
        patient -> zorblaxPortal.frontend "Открывает приложение" "HTTPS"
        zorblaxPortal.frontend -> zorblaxPortal.backend "Вызывает API" "HTTP"
