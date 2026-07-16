"""Streamlit chat assistant grounded on the scraped TCEB MICE data, via Azure OpenAI.

Run:
    pip install -r requirements.txt
    # fill in .env (copy from .env.example)
    streamlit run app.py
"""
import os
from datetime import datetime

import streamlit as st
from dotenv import load_dotenv
from openai import AzureOpenAI

from knowledge import Knowledge, data_signature

load_dotenv()

ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT")
API_KEY = os.getenv("AZURE_OPENAI_API_KEY")
DEPLOYMENT = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt5.6terra")
API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
MAX_TOKENS = int(os.getenv("AZURE_OPENAI_MAX_TOKENS", "2000"))
REASONING_EFFORT = os.getenv("AZURE_OPENAI_REASONING_EFFORT")  # optional; reasoning models only

SYSTEM_PROMPT = """คุณคือผู้ช่วยวิเคราะห์ข้อมูลอุตสาหกรรมไมซ์ (MICE) ของ TCEB DataHub
กติกา:
- ตอบโดยอ้างอิงเฉพาะ "ข้อมูลอ้างอิง" ด้านล่างเท่านั้น ห้ามเดาหรือแต่งตัวเลขเอง
- ถ้าข้อมูลไม่พอ ให้บอกตรง ๆ แล้วแนะนำชุดข้อมูล/แดชบอร์ด/รายงานที่เกี่ยวข้อง
- ระบุชื่อชุดข้อมูลที่ใช้ในการตอบ และจัดรูปแบบตัวเลขให้อ่านง่าย
- ตอบเป็นภาษาเดียวกับคำถามของผู้ใช้ (ค่าเริ่มต้น: ภาษาไทย)

=== ข้อมูลอ้างอิง ===
{context}
"""


@st.cache_resource
def get_client():
    if not (ENDPOINT and API_KEY):
        return None
    return AzureOpenAI(azure_endpoint=ENDPOINT, api_key=API_KEY, api_version=API_VERSION)


@st.cache_resource
def _kb_for(sig):
    return Knowledge()


def get_kb():
    # keyed on data-file mtimes: a fresh scrape (เช่น scheduled task รายวัน)
    # ถูกโหลดใหม่เองในการโต้ตอบครั้งถัดไป โดยไม่ต้อง restart แอป
    return _kb_for(data_signature())


def stream_reply(client, messages):
    kwargs = dict(model=DEPLOYMENT, messages=messages, stream=True,
                  max_completion_tokens=MAX_TOKENS)
    if REASONING_EFFORT:
        kwargs["reasoning_effort"] = REASONING_EFFORT
    for chunk in client.chat.completions.create(**kwargs):
        if chunk.choices:
            delta = chunk.choices[0].delta
            if delta and delta.content:
                yield delta.content


st.set_page_config(page_title="MICE Data Assistant", page_icon="📊", layout="centered")
st.title("📊 ผู้ช่วยข้อมูลไมซ์ (TCEB DataHub)")

client = get_client()
kb = get_kb()

with st.sidebar:
    st.subheader("สถานะการเชื่อมต่อ")
    st.write("Endpoint:", "✅" if ENDPOINT else "❌ ไม่ได้ตั้งค่า")
    st.write("API key:", "✅" if API_KEY else "❌ ไม่ได้ตั้งค่า")
    st.write("Deployment:", f"`{DEPLOYMENT}`")
    st.write("API version:", f"`{API_VERSION}`")
    st.caption(f"ข้อมูล: {len(kb.datasets)} datasets · {len(kb.dashboards)} dashboards · "
               f"{len(kb.reports)} reports · {len(kb.assoc_groups)} สมาคม")
    st.caption("ข้อมูลอัปเดตล่าสุด: "
               + datetime.fromtimestamp(max(data_signature())).strftime("%d/%m/%Y %H:%M"))
    if st.button("ล้างประวัติการสนทนา"):
        st.session_state.messages = []
        st.rerun()
    with st.expander("ชุดข้อมูลที่ตอบได้"):
        for d in kb.datasets:
            st.markdown(f"- {d['name']}")

if "messages" not in st.session_state:
    st.session_state.messages = []

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

prompt = st.chat_input("ถามเกี่ยวกับข้อมูลไมซ์ เช่น รายได้ / จำนวนนักเดินทาง / งานแสดงสินค้า...")
if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    if client is None:
        with st.chat_message("assistant"):
            st.error("ยังไม่ได้ตั้งค่า Azure OpenAI — กรอก AZURE_OPENAI_ENDPOINT และ "
                     "AZURE_OPENAI_API_KEY ในไฟล์ .env ก่อน")
    else:
        context = kb.build_context(prompt)
        api_messages = (
            [{"role": "system", "content": SYSTEM_PROMPT.format(context=context)}]
            + st.session_state.messages
        )
        with st.chat_message("assistant"):
            try:
                answer = st.write_stream(stream_reply(client, api_messages))
            except Exception as e:  # surface Azure errors (api-version, deployment, quota)
                answer = None
                st.error(f"เรียก Azure OpenAI ไม่สำเร็จ: {e}")
        if answer:
            st.session_state.messages.append({"role": "assistant", "content": answer})
