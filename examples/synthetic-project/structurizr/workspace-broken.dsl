workspace "Zorblax Clinic" "Вымышленная клиника для демонстрации архитектора" {
    !identifiers hierarchical

    model {
        // Все данные в этом проекте вымышленные. Секреты подложены намеренно: на них проверяются scan, guard и маскирование.
        !include "domains/portal/model-broken.dsl"
    }

    views {
        !include "domains/portal/view.dsl"

        styles {
            element "Person" {
                shape Person
                background #1168bd
            }
        }
    }
}
