import os
import asyncio
import uuid
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from openai import AsyncOpenAI

# 1. Завантаження змінних оточення
BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
MY_TELEGRAM_ID = int(os.getenv("MY_TELEGRAM_ID"))
CHANNEL_ID = os.getenv("CHANNEL_ID")  # Наприклад: "@my_channel_username" або "-100123456789"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
ai_client = AsyncOpenAI(api_key=OPENAI_API_KEY)

PROCESSED_POSTS = set()
POSTS_DATA = {}  # { internal_id: {"original_translation": ..., "styled_text": ..., "url": ...} }

# Стан для редагування тексту через FSM
class EditPostState(StatesGroup):
    waiting_for_new_text = State()

# 2. Обробка через GPT-4o-mini (з прив'язкою до ТВОГО авторського стилю)
async def process_text_with_ai(raw_text: str) -> tuple[str, str]:
    prompt = (
        "Ти — редактор українського Telegram-каналу про новини, світло та життя в Грузії.\n"
        "Твоє завдання — обробити вхідний текст з грузинської мови та повернути ДВА варіанти українською мовою у чіткому форматі.\n\n"
        "ВАРІАНТ 1 (Точний переклад):\n"
        "- Сухий, суто фактологічний переклад без змін та прикрас.\n\n"
        "ВАРІАНТ 2 (Стилізований пост у точному стилі каналу):\n"
        "Перепиши новину, СУВОРO дотримуючись таких правил стилю:\n"
        "1. Починай з помітного заголовка з тематичним емодзі на початку (наприклад: ⚡️, 💔, ⚠️, 🏛️, 🔌).\n"
        "2. Використовуй короткі речення та розбивай текст на мікро-абзаци (1-2 речення).\n"
        "3. Виділяй ключові тези **жирним шрифтом**.\n"
        "4. Для цитат використовуй іконку 💬 та курсив.\n"
        "5. Якщо новина містить практичну користь чи попередження — обов'язково додавай блок «💡 ПОРАДА:» або «❗️УВАГА:» наприкінці.\n"
        "6. Тон: оперативний, дружній, структурований, без канцеляритизму.\n\n"
        "ОРІЄНТИРИ СТИЛЮ (Приклади реальних постів каналу):\n"
        "--- Приклад 1 ---\n"
        "💔Знамениті «скляні труби» Rike Concert Hall в парку Ріке вирішили остаточно знести\n\n"
        "Будівлю звели ще в 2012 році, але за всі 14 років там не відбулося жодного концерту. Змінилася влада, футуристичний проєкт закинули, і він просто стояв порожнім у самому центрі столиці.\n\n"
        "До кінця року комплекс повністю розберуть. Що буде замість нього?\n"
        "З високою ймовірністю — черговий готель.\n"
        "Бізнес виявився прагматичнішим за мистецтво.\n\n"
        "--- Приклад 2 ---\n"
        "⚠️ВІДНОВЛЕННЯ ЙДЕ З ПЕРЕБОЯМИ 🔌\n\n"
        "У деяких районах Батумі та інших міст жителі повідомляють: світло увімкнули буквально на хвилину і знову вимкнули.\n\n"
        "Наразі відновлення часткове. Схоже, енергосистема ще нестабільна після аварії.\n\n"
        "💡 ПОРАДА:\n"
        "Якщо у вас з'явилося світло, не вмикайте одразу потужні прилади. Краще вимкніть чутливу електроніку з розеток.\n"
        "-------------------\n\n"
        "ВІДПОВІДЬ НАДАЙ СТРOГО У ТАКОМУ ФОРМАТІ:\n"
        "===TRANSLATION===\n"
        "[тут точний переклад]\n"
        "===STYLED===\n"
        "[тут стилізована версія у стилі каналу]\n\n"
        f"Вхідний текст для обробки:\n{raw_text}"
    )

    try:
        response = await ai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3
        )
        content = response.choices[0].message.content
        
        if "===TRANSLATION===" in content and "===STYLED===" in content:
            parts = content.split("===STYLED===")
            translation = parts[0].replace("===TRANSLATION===", "").strip()
            styled = parts[1].strip()
            return translation, styled
        else:
            return content, content
            
    except Exception as e:
        print(f"Помилка OpenAI API: {e}")
        return raw_text, raw_text

# 3. Генерація клавіатури для керування постом
def get_post_keyboard(internal_id: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🚀 Опублікувати", callback_data=f"publish:{internal_id}"),
            InlineKeyboardButton(text="✏️ Редагувати", callback_data=f"edit:{internal_id}")
        ],
        [
            InlineKeyboardButton(text="❌ Відхилити", callback_data=f"reject:{internal_id}"),
            InlineKeyboardButton(text="🔗 Джерело у FB", url=url)
        ]
    ])

# 4. Обробник кнопок (Callback Handlers)
@dp.callback_query(F.data.startswith("publish:"))
async def publish_post_handler(callback: types.CallbackQuery):
    internal_id = callback.data.split(":")[1]
    post_info = POSTS_DATA.get(internal_id)

    if not post_info:
        await callback.answer("⚠️ Пост не знайдено або він застарів.", show_alert=True)
        return

    try:
        # Публікуємо стилізовану версію у Telegram-канал
        await bot.send_message(
            chat_id=CHANNEL_ID,
            text=post_info["styled_text"],
            parse_mode="Markdown"
        )
        
        await callback.message.edit_text(
            f"✅ **ОПУБЛІКОВАНО В КАНАЛ!**\n\n{post_info['styled_text']}",
            parse_mode="Markdown"
        )
        await callback.answer("Успішно опубліковано!")
        
        # Очищуємо пам'ять
        POSTS_DATA.pop(internal_id, None)
        
    except Exception as e:
        print(f"Помилка публікації: {e}")
        await callback.answer(f"Помилка публікації: {e}", show_alert=True)

@dp.callback_query(F.data.startswith("reject:"))
async def reject_post_handler(callback: types.CallbackQuery):
    internal_id = callback.data.split(":")[1]
    POSTS_DATA.pop(internal_id, None)
    
    await callback.message.edit_text("🗑 **Пост відхилено та видалено.**")
    await callback.answer("Видалено")

@dp.callback_query(F.data.startswith("edit:"))
async def start_edit_handler(callback: types.CallbackQuery, state: FSMContext):
    internal_id = callback.data.split(":")[1]
    post_info = POSTS_DATA.get(internal_id)

    if not post_info:
        await callback.answer("⚠️ Пост застарів.", show_alert=True)
        return

    # Зберігаємо ID поста у стан FSM та переводимо юзера в режим очікування тексту
    await state.update_data(editing_id=internal_id, message_id=callback.message.message_id)
    await state.set_state(EditPostState.waiting_for_new_text)

    await callback.message.answer(
        "✏️ **Надішли сюди виправлений варіант поста.**\n\n"
        "Скопіюй поточний текст нижче, відредагуй його як треба та надішли наступним повідомленням:"
    )
    # Окремим повідомленням кидаємо текст для зручного копіювання з мобілки
    await callback.message.answer(f"`{post_info['styled_text']}`", parse_mode="Markdown")
    await callback.answer()

# 5. Хендлер прийому відредагованого тексту
@dp.message(EditPostState.waiting_for_new_text)
async def process_new_post_text(message: types.Message, state: FSMContext):
    user_data = await state.get_data()
    internal_id = user_data.get("editing_id")
    post_info = POSTS_DATA.get(internal_id)

    if not post_info:
        await message.answer("⚠️ Помилка: пост не знайдено.")
        await state.clear()
        return

    # Оновлюємо стилізований текст у пам'яті
    post_info["styled_text"] = message.text
    await state.clear()

    # Оновлюємо початкове картка-повідомлення з новим текстом
    updated_message_text = (
        f"📌 **Джерело:** {post_info['page_name']}\n"
        f"───────────────────\n"
        f"📖 **Оригінал (Точний переклад):**\n"
        f"{post_info['original_translation']}\n\n"
        f"───────────────────\n"
        f"✨ **Стилізовано (ВІДРЕДАГОВАНО ВРУЧНУ):**\n"
        f"{post_info['styled_text']}"
    )

    await bot.send_message(
        chat_id=MY_TELEGRAM_ID,
        text=f"✅ **Текст оновлено!** Перевір картку вище та натисни «Опублікувати».",
        reply_to_message_id=user_data.get("message_id")
    )
    
    # Оновлюємо саме меню
    await bot.edit_message_text(
        chat_id=MY_TELEGRAM_ID,
        message_id=user_data.get("message_id"),
        text=updated_message_text,
        parse_mode="Markdown",
        reply_markup=get_post_keyboard(internal_id, post_info["url"])
    )

# 6. Webhook для Apify (PRO-версія: самостійно забирає дані через API)
async def handle_apify_webhook(request):
    try:
        data = await request.json()
        print("📦 ОТРИМАНО ВЕБХУК ВІД APIFY.")
        
        if not data:
            return web.Response(text="OK (empty)", status=200)

        posts = []
        
        # 1. Перевіряємо, чи це стандартний вебхук (є datasetId)
        dataset_id = data.get("resource", {}).get("defaultDatasetId")
        
        if dataset_id:
            print(f"🔗 Знайдено ID датасету: {dataset_id}. Завантажуємо пости...")
            url = f"https://api.apify.com/v2/datasets/{dataset_id}/items"
            
            # Робимо запит до Apify напряму
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        posts = await resp.json()
                        print(f"📥 Успішно завантажено {len(posts)} постів!")
                    else:
                        print(f"❌ Помилка завантаження датасету: {resp.status}")
        else:
            # 2. Резервний варіант (якщо прийшли прямі дані)
            if isinstance(data, dict):
                posts = data.get("items") or data.get("defaultDatasetItems") or [data]
            elif isinstance(data, list):
                posts = data

        print(f"🔍 Кількість постів для обробки: {len(posts)}")

        for i, post in enumerate(posts):
            print(f"\n--- Обробка поста #{i+1} ---")
            if not isinstance(post, dict):
                continue

            # Шукаємо текст
            raw_text = post.get("Text") or post.get("text") or post.get("previewDescription") or ""
            
            if not isinstance(raw_text, str) or len(raw_text.strip()) < 15:
                print(f"⏭️ Пропуск: Текст відсутній або надто короткий.")
                continue

            # Шукаємо ID або генеруємо з тексту
            post_id = post.get("postId") or post.get("id") or post.get("url") or post.get("facebookUrl")
            if not post_id:
                post_id = str(hash(raw_text.strip()))
                
            if post_id in PROCESSED_POSTS:
                print(f"⏭️ Пропуск: Пост вже оброблявся.")
                continue

            print("✅ Дані коректні! Відправляємо до AI...")
            PROCESSED_POSTS.add(post_id)

            page_name = post.get("pageName") or post.get("Page Name") or "Facebook Джерело"
            post_url = post.get("url") or post.get("facebookUrl") or "https://www.facebook.com"
            internal_id = str(uuid.uuid4())[:8]

            # Переклад та стилізація через AI
            translation, styled = await process_text_with_ai(raw_text)

            POSTS_DATA[internal_id] = {
                "original_translation": translation,
                "styled_text": styled,
                "url": post_url,
                "page_name": page_name
            }

            card_text = (
                f"📌 **Джерело:** {page_name}\n"
                f"───────────────────\n"
                f"📖 **Оригінал (Точний переклад):**\n"
                f"{translation}\n\n"
                f"───────────────────\n"
                f"✨ **Стилізовано під канал:**\n"
                f"{styled}"
            )

            await bot.send_message(
                chat_id=MY_TELEGRAM_ID,
                text=card_text,
                parse_mode="Markdown",
                reply_markup=get_post_keyboard(internal_id, post_url)
            )
            print("🚀 Картка успішно відправлена в Telegram!")

        return web.Response(text="OK", status=200)

    except Exception as e:
        print(f"❌ Критична помилка обробки Webhook: {e}")
        return web.Response(text="Handled Error", status=200)

# 7. Запуск сервера та Polling для Bot Dispatcher (FSM та кнопки)
app = web.Application()
app.router.add_post('/apify-webhook', handle_apify_webhook)

async def main():
    # Запускаємо сервер для Webhook від Apify
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    print(f"🚀 HTTP Сервер запущено на порту {port}")
    await site.start()

    # Запускаємо обробник подій Telegram (для роботи кнопок та FSM)
    print("🤖 Бот слухає кнопки та повідомлення...")
    await dp.start_polling(bot)

if __name__ == '__main__':
    asyncio.run(main())
