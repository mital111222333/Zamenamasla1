"""Сообщения об ошибках от сервера — на узбекском.

Тексты ошибок в коде написаны по-русски. Точка с узбекским интерфейсом
видела их как есть: «Xatolik: точка не найдена». Здесь — перевод готовых
сообщений; подстановка происходит в одном месте (webapp._translate_error).
Новую ошибку можно писать по-русски, как раньше, и добавить строку сюда."""

from security import PASSWORD_MAX, PASSWORD_MIN

ERR_UZ = {
    f"пароль — минимум {PASSWORD_MIN} символов": f"parol — kamida {PASSWORD_MIN} ta belgi",
    f"пароль — не длиннее {PASSWORD_MAX} символов": f"parol — {PASSWORD_MAX} ta belgidan oshmasin",
    "этот пароль слишком простой и часто встречается — придумайте другой":
        "bu parol juda oddiy va ko'p uchraydi — boshqasini o'ylab toping",
    "пароль не должен совпадать с логином": "parol login bilan bir xil bo'lmasligi kerak",
    # доступ и вход
    "недоступно для этого аккаунта": "bu akkaunt uchun yopiq",
    "недоступно": "mavjud emas",
    "нет доступа к этой точке": "bu nuqtaga kirish huquqi yo'q",
    "это не ваша точка": "bu sizning nuqtangiz emas",
    "цену продажи меняет главная точка": "sotuv narxini bosh nuqta o'zgartiradi",
    "это не ваш филиал": "bu sizning filialingiz emas",
    "только для главной точки": "faqat bosh nuqta uchun",
    "только главная или самостоятельная точка": "faqat bosh yoki mustaqil nuqta uchun",
    "точка не найдена": "nuqta topilmadi",
    "филиал не найден": "filial topilmadi",
    "сотрудник не найден": "xodim topilmadi",
    "такой логин уже занят": "bunday login band",
    "укажите логин": "loginni kiriting",
    "заполните все поля": "barcha maydonlarni to'ldiring",
    "неверный или просроченный код": "kod noto'g'ri yoki muddati o'tgan",
    "слишком много запросов — подождите минуту": "so'rovlar juda ko'p — bir daqiqa kuting",
    "слишком много запросов — подождите 10 минут и попробуйте снова":
        "so'rovlar juda ko'p — 10 daqiqa kutib, qayta urinib ko'ring",
    "не удалось отправить код в Telegram, попробуйте позже или обратитесь к администратору":
        "kodni Telegramga yuborib bo'lmadi, keyinroq urinib ko'ring yoki administratorga murojaat qiling",
    "не удалось отправить код: проверьте логин. Если к точке не привязан "
    "Telegram — обратитесь к администратору платформы для сброса пароля":
        "kod yuborilmadi: loginni tekshiring. Agar nuqtaga Telegram ulanmagan bo'lsa — "
        "parolni tiklash uchun platforma administratoriga murojaat qiling",
    "запрос с чужого сайта отклонён": "boshqa saytdan kelgan so'rov rad etildi",
    "запрос ещё выполняется — подождите и обновите страницу": "so'rov hali bajarilmoqda — kuting va sahifani yangilang",
    "файл слишком большой": "fayl juda katta",
    "файл не выбран": "fayl tanlanmagan",
    # машины и записи
    "машина не найдена": "mashina topilmadi",
    "запись не найдена": "yozuv topilmadi",
    "не найдено": "topilmadi",
    "госномер и имя обязательны": "davlat raqami va ism majburiy",
    "машина не найдена, или новый госномер уже занят другой машиной":
        "mashina topilmadi yoki yangi davlat raqami boshqa mashinada bor",
    "неверная дата": "sana noto'g'ri",
    "неверные данные": "ma'lumotlar noto'g'ri",
    # позиции чека
    "неверный список позиций": "pozitsiyalar ro'yxati noto'g'ri",
    "неверная позиция": "pozitsiya noto'g'ri",
    "у позиции нет названия": "pozitsiyaning nomi yo'q",
    "неверное число в позиции": "pozitsiyadagi son noto'g'ri",
    "неверный товар в позиции": "pozitsiyadagi mahsulot noto'g'ri",
    "бонус — только товар со склада": "bonus — faqat ombordagi mahsulot",
    "бонус — только товар со склада этой точки": "bonus — faqat shu nuqta omboridagi mahsulot",
    "неверная скидка": "chegirma noto'g'ri",
    # долги и расходы
    "укажите сумму платежа и период для рассрочки": "to'lov summasi va bo'lib to'lash davrini kiriting",
    "укажите положительную сумму платежа": "to'lov summasini kiriting (0 dan katta)",
    "укажите положительную сумму": "summani kiriting (0 dan katta)",
    "укажите категорию": "kategoriyani kiriting",
    "укажите сумму и число месяца (1-28)": "summa va oy kunini kiriting (1-28)",
    "долг не найден": "qarz topilmadi",
    "долг уже закрыт": "qarz allaqachon yopilgan",
    "долг списан — платежи по нему не отменяются": "qarz hisobdan chiqarilgan — to'lovlari bekor qilinmaydi",
    "платёж не найден или уже отменён": "to'lov topilmadi yoki allaqachon bekor qilingan",
    # склад
    "товар не найден": "mahsulot topilmadi",
    "укажите название товара": "mahsulot nomini kiriting",
    "неверная цена": "narx noto'g'ri",
    "количество должно быть больше нуля": "miqdor noldan katta bo'lishi kerak",
    "Склад не включён для вашей точки": "Ombor nuqtangiz uchun yoqilmagan",
    "Склад магазина не включён": "Do'kon ombori yoqilmagan",
    "курс задаёт главная точка": "kursni bosh nuqta belgilaydi",
    "укажите положительное число": "0 dan katta son kiriting",
    "укажите курс, по которому вводили товары": "mahsulotlar kiritilgan kursni yozing",
    # SMS
    "SMS не включены для вашей точки": "SMS nuqtangiz uchun yoqilmagan",
    "укажите email от Eskiz": "Eskiz emailini kiriting",
    "укажите пароль от Eskiz": "Eskiz parolini kiriting",
    "не заданы данные Eskiz для этой точки": "bu nuqta uchun Eskiz ma'lumotlari kiritilmagan",
    # подписка и подключение
    "выберите срок": "muddatni tanlang",
    "нет филиалов для оплаты": "to'lov uchun filiallar yo'q",
    "неверный список": "ro'yxat noto'g'ri",
    "не выбрано ни одной точки": "birorta nuqta tanlanmagan",
    "неверный срок": "muddat noto'g'ri",
    "неизвестное действие": "noma'lum amal",
    "неверная сумма": "summa noto'g'ri",
    "неверная точка": "nuqta noto'g'ri",
}
