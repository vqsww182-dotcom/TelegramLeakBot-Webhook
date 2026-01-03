import os
import logging
import asyncio
import requests
import threading
import io
import re
from random import randint
from flask import Flask, request, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, ContextTypes, CommandHandler, MessageHandler, filters, CallbackQueryHandler

# إعداد السجلات (Logging)
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# --- إعدادات البوت ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
LEAKOSINT_API_TOKEN = os.environ.get("LEAKOSINT_API_TOKEN")
LEAKOSINT_URL = os.environ.get("LEAKOSINT_URL", "https://leakosintapi.com/")
PORT = int(os.environ.get("PORT", 5000))
RENDER_EXTERNAL_URL = os.environ.get("RENDER_EXTERNAL_URL")

# ذاكرة مؤقتة
cash_reports = {}
raw_data_storage = {}

# استيراد مكتبات PDF ومعالجة النصوص العربية
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import arabic_reshaper
from bidi.algorithm import get_display

# تحميل خط عربي
FONT_PATH = 'Amiri-Regular.ttf'
if os.path.exists(FONT_PATH):
    pdfmetrics.registerFont(TTFont('Arabic', FONT_PATH))

def ar(text):
    """معالجة النصوص العربية للعرض الصحيح في PDF."""
    if not text: return ""
    reshaped = arabic_reshaper.reshape(str(text))
    return get_display(reshaped)

def security_watermark(c, doc):
    """إضافة علامة مائية للتقرير."""
    c.saveState()
    try:
        c.setFont("Arabic", 45)
    except:
        c.setFont("Helvetica-Bold", 45)
    c.setFillColorRGB(0.85, 0.85, 0.85)
    c.setFillAlpha(0.15)
    watermark_text = ar("سري • تقرير أمني")
    for x in range(0, 600, 200):
        for y in range(0, 800, 200):
            c.saveState()
            c.translate(x, y)
            c.rotate(35)
            c.drawCentredString(0, 0, watermark_text)
            c.restoreState()
    c.restoreState()

def generate_pdf_report(filename_or_buffer, title, info_dict, footer_text):
    """توليد ملف PDF للتقرير."""
    doc = SimpleDocTemplate(
        filename_or_buffer,
        pagesize=A4,
        rightMargin=2*cm,
        leftMargin=2*cm,
        topMargin=2*cm,
        bottomMargin=2*cm
    )
    elements = []
    font_name = 'Arabic' if os.path.exists(FONT_PATH) else 'Helvetica-Bold'
    
    title_text = f"<para align='center'><font name='{font_name}' size='18'><b>{ar(title)}</b></font></para>"
    elements.append(Paragraph(title_text, getSampleStyleSheet()["Normal"]))
    elements.append(Spacer(1, 12))

    table_data = [[ar("الحقل"), ar("القيمة")]]
    for key, value in info_dict.items():
        table_data.append([ar(key), ar(value)])

    if len(table_data) > 1:
        t = Table(table_data, colWidths=[6*cm, 10*cm])
        t.setStyle(TableStyle([
            ('FONT', (0, 0), (-1, -1), font_name),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#0A2A66")),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('BACKGROUND', (0, 1), (-1, -1), colors.whitesmoke),
            ('GRID', (0, 0), (-1, -1), 1, colors.grey),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(t)
    
    elements.append(Spacer(1, 24))
    footer_para = f"<para align='center'><font name='{font_name}' size='10'><i>{ar(footer_text)}</i></font></para>"
    elements.append(Paragraph(footer_para, getSampleStyleSheet()["Normal"]))
    doc.build(elements, onFirstPage=security_watermark, onLaterPages=security_watermark)

def check_leaks_leakosint(query, query_id):
    """البحث عن التسريبات عبر Leakosint API."""
    try:
        data = {"token": LEAKOSINT_API_TOKEN, "request": query, "limit": 300, "lang": "ar"}
        response = requests.post(LEAKOSINT_URL, json=data).json()
        if "Error code" in response or not response.get("List"): return None
        
        raw_data_storage[str(query_id)] = response["List"]
        cash_reports[str(query_id)] = []
        
        for db_name, db_info in response.get("List", {}).items():
            if db_name == "No results found": continue
            text_parts = [f"💻 <b>كمبيوتر الأمن العام</b>", ""]
            info_leak = db_info.get("InfoLeak", "")
            years = re.findall(r'\b(20\d{2}|19\d{2})\b', info_leak + " " + db_name)
            leak_year = years[0] if years else "غير محدد"
            text_parts.append(f"📅 <b>سنة التسريب:</b> {leak_year}")
            text_parts.append(f"🔹 <b>المصدر:</b> {db_name}\n")
            for report_data in db_info.get("Data", []):
                for col_name, col_val in report_data.items():
                    text_parts.append(f"<b>{col_name}</b>: {col_val}")
                text_parts.append("")
            full_text = "\n".join(text_parts)
            if len(full_text) > 3500: full_text = full_text[:3500] + "\n\n... (بيانات مقصوصة)"
            cash_reports[str(query_id)].append(full_text)
        return cash_reports[str(query_id)]
    except Exception as e:
        logger.error(f"Error in leakosint: {e}")
        return None

def create_pagination_keyboard(query_id, page_id, count_page):
    keyboard = []
    if count_page > 1:
        keyboard.append([
            InlineKeyboardButton("<<", callback_data=f"page|{query_id}|{page_id-1}"),
            InlineKeyboardButton(f"{page_id+1}/{count_page}", callback_data="none"),
            InlineKeyboardButton(">>", callback_data=f"page|{query_id}|{page_id+1}")
        ])
    keyboard.append([InlineKeyboardButton("📄 طباعة المعلومات الشخصية (PDF)", callback_data=f"pdf_basic|{query_id}")])
    keyboard.append([InlineKeyboardButton("📄 طباعة كافة البيانات (PDF)", callback_data=f"pdf_full|{query_id}")])
    return InlineKeyboardMarkup(keyboard)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "💻 <b>كمبيوتر الأمن العام</b>\n\nأدخل بيانات الهدف (إيميل، اسم مستخدم، رقم هاتف) لبدء المسح.",
        parse_mode='HTML'
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.message.text.strip()
    if not query: return
    query_id = randint(1000000, 9999999)
    await update.message.reply_text("⏳ جاري استخراج البيانات من قواعد البيانات المركزية...", parse_mode='HTML')
    report = check_leaks_leakosint(query, query_id)
    if not report:
        await update.message.reply_text("✅ لم يتم العثور على تسريبات لهذا الهدف.")
        return
    markup = create_pagination_keyboard(query_id, 0, len(report))
    await update.message.reply_text(report[0], parse_mode='HTML', reply_markup=markup)

async def button_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data.split('|')
    action = data[0]
    if action == "none":
        await query.answer()
        return
    if action == "page":
        query_id, page_id = data[1], int(data[2])
        if query_id not in cash_reports:
            await query.answer("⚠️ انتهت صلاحية هذه النتائج.")
            return
        report = cash_reports[query_id]
        count = len(report)
        if page_id < 0: page_id = count - 1
        elif page_id >= count: page_id = 0
        markup = create_pagination_keyboard(query_id, page_id, count)
        await query.edit_message_text(report[page_id], parse_mode='HTML', reply_markup=markup)
    elif action.startswith("pdf_"):
        query_id = data[1]
        if query_id not in raw_data_storage:
            await query.answer("⚠️ البيانات غير متوفرة للطباعة.")
            return
        await query.answer("⏳ جاري توليد ملف PDF رسمي...")
        full_data = raw_data_storage[query_id]
        is_full = (action == "pdf_full")
        report_data = {}
        for db_name, db_info in full_data.items():
            for entry in db_info.get("Data", []):
                for k, v in entry.items():
                    if not is_full and k.lower() in ['password', 'hash', 'credential', 'secret', 'key']: continue
                    if k not in report_data: report_data[k] = str(v)
        buffer = io.BytesIO()
        generate_pdf_report(buffer, "Security Information Report", report_data, "Public Security - Kingdom of Saudi Arabia | Official Copy")
        buffer.seek(0)
        await context.bot.send_document(
            chat_id=query.message.chat_id,
            document=buffer,
            filename=f"Security_Report_{query_id}.pdf",
            caption="📄 <b>تم توليد التقرير المجدول بنجاح.</b>\nتحيات الأمن العام السعودي",
            parse_mode='HTML'
        )

# إعداد تطبيق التليجرام
application = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
application.add_handler(CommandHandler('start', start))
application.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_message))
application.add_handler(CallbackQueryHandler(button_click))

@app.route('/webhook', methods=['POST'])
def webhook():
    """استقبال التحديثات من تيليجرام عبر Webhook."""
    if request.method == "POST":
        update = Update.de_json(request.get_json(force=True), application.bot)
        asyncio.run(application.process_update(update))
        return 'ok', 200

@app.route('/')
def index():
    return "Bot is running", 200

if __name__ == '__main__':
    if RENDER_EXTERNAL_URL:
        # تشغيل بـ Webhook على Render
        webhook_url = f"{RENDER_EXTERNAL_URL}/webhook"
        logger.info(f"Setting webhook to: {webhook_url}")
        # ملاحظة: في بيئة الإنتاج يفضل استخدام gunicorn لتشغيل Flask
        # وسنقوم بضبط الـ Webhook يدوياً أو عبر التطبيق
        app.run(host='0.0.0.0', port=PORT)
    else:
        # تشغيل بـ Polling للتطوير المحلي
        logger.info("Starting polling...")
        application.run_polling()
