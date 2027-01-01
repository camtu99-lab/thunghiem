import hashlib, hmac, json, os, re
from datetime import datetime, timedelta, timezone
from math import gcd

import gspread
import streamlit as st
from google import genai
from google.genai import types
from sympy import Matrix, ilcm

st.set_page_config(page_title="Trợ lý Hóa học", page_icon="⚗️")

# ---------- GOOGLE SHEETS ----------
@st.cache_resource
def book():
    info = json.loads(st.secrets["GCP_SERVICE_ACCOUNT_JSON"])
    return gspread.service_account_from_dict(info).open_by_key(st.secrets["HISTORY_SHEET_ID"])

def sheet(name, header):
    try:
        return book().worksheet(name)
    except gspread.WorksheetNotFound:
        ws = book().add_worksheet(name, rows=1000, cols=len(header))
        ws.append_row(header)
        return ws

def now():
    return datetime.now(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M:%S")

def users():
    return sheet("tai_khoan", ["tai_khoan", "salt", "mat_khau_ma_hoa", "ngay_tao"])

def find_user(name):
    return next((r for r in users().get_all_values()[1:] if r and r[0] == name), None)

def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()

def log_login(name, result):
    sheet("dang_nhap", ["thoi_gian", "tai_khoan", "ket_qua"]).append_row([now(), name, result])

# ---------- ĐĂNG NHẬP ----------
def login_page():
    st.title("⚗️ Trợ lý Hóa học")
    tab_in, tab_up = st.tabs(["Đăng nhập", "Đăng ký"])
    with tab_in, st.form("login"):
        name = st.text_input("Tài khoản").strip().lower()
        pw = st.text_input("Mật khẩu", type="password")
        if st.form_submit_button("Đăng nhập"):
            row = find_user(name)
            ok = bool(row) and hmac.compare_digest(hash_pw(pw, row[1]), row[2])
            log_login(name, "thành công" if ok else "sai")
            if ok:
                st.session_state.user = name
                st.rerun()
            st.error("Sai tài khoản hoặc mật khẩu.")
    with tab_up, st.form("register"):
        name = st.text_input("Tài khoản mới (chữ không dấu, số)").strip().lower()
        pw = st.text_input("Mật khẩu (từ 6 ký tự)", type="password")
        code = st.text_input("Mã lớp do giáo viên cấp", type="password")
        if st.form_submit_button("Tạo tài khoản"):
            if code != st.secrets["CLASS_CODE"]:
                st.error("Mã lớp không đúng.")
            elif not re.fullmatch(r"[a-z0-9_.]{3,30}", name) or len(pw) < 6:
                st.error("Tài khoản 3–30 ký tự không dấu, mật khẩu từ 6 ký tự.")
            elif find_user(name):
                st.error("Tài khoản đã tồn tại.")
            else:
                salt = os.urandom(16).hex()
                users().append_row([name, salt, hash_pw(pw, salt), now()])
                st.success("Đã tạo. Chuyển sang thẻ Đăng nhập.")

# ---------- CÂN BẰNG PTHH ----------
def count_atoms(formula):
    total = {}
    for part in re.split(r"[.·]", formula):
        mult, body = re.fullmatch(r"(\d*)(.*)", part).groups()
        tokens = re.findall(r"[A-Z][a-z]?|\d+|[()\[\]]", body)
        if not body or "".join(tokens) != body:
            raise ValueError(f"Không đọc được công thức: {formula}")
        stack, last = [{}], {}
        for t in tokens:
            if t in "([":
                stack.append({}); last = {}
            elif t in ")]":
                last = stack.pop()
                for e, n in last.items():
                    stack[-1][e] = stack[-1].get(e, 0) + n
            elif t.isdigit():
                for e, n in last.items():
                    stack[-1][e] += n * (int(t) - 1)
                last = {}
            else:
                stack[-1][t] = stack[-1].get(t, 0) + 1
                last = {t: 1}
        if len(stack) != 1:
            raise ValueError(f"Thiếu dấu ngoặc: {formula}")
        for e, n in stack[0].items():
            total[e] = total.get(e, 0) + n * int(mult or 1)
    return total

def balance(text):
    sides = re.split(r"->|→|=", text.replace(" ", ""))
    if len(sides) != 2:
        raise ValueError("Cần đúng một mũi tên, ví dụ: Fe + O2 -> Fe3O4")
    left, right = ([re.sub(r"^\d+|[↑↓]", "", f) for f in s.split("+")] for s in sides)
    atoms = [count_atoms(f) for f in left + right]
    if set().union(*atoms[:len(left)]) != set().union(*atoms[len(left):]):
        raise ValueError("Hai vế không cùng các nguyên tố.")
    elements = sorted(set().union(*atoms))
    m = Matrix([[a.get(e, 0) * (1 if i < len(left) else -1) for i, a in enumerate(atoms)] for e in elements])
    ns = m.nullspace()
    if len(ns) != 1:
        raise ValueError("Không cân bằng được duy nhất. Hãy kiểm tra hoặc tách phản ứng.")
    k = ilcm(1, *[x.q for x in ns[0]])
    nums = [int(x * k) for x in ns[0]]
    if all(n < 0 for n in nums):
        nums = [-n for n in nums]
    if not all(n > 0 for n in nums):
        raise ValueError("Có chất không tham gia hợp lý, hãy kiểm tra sản phẩm.")
    g = gcd(*nums)
    sub = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
    def show(f, n):
        n //= g
        f = re.sub(r"(?<=[A-Za-z)\]])\d+", lambda x: x[0].translate(sub), f)
        return f"{n if n > 1 else ''}{f}"
    terms = [show(f, n) for f, n in zip(left + right, nums)]
    return " + ".join(terms[:len(left)]) + " → " + " + ".join(terms[len(left):])

# ---------- GEMINI ----------
def ask_gemini(question, image):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    contents = [question or "Giải bài trong ảnh."]
    if image:
        contents.append(types.Part.from_bytes(data=image.getvalue(), mime_type=image.type))
    rule = ("Bạn là giáo viên Hóa THPT Việt Nam. Giải từng bước bằng tiếng Việt, "
            "viết PTHH đã cân bằng, ghi điều kiện phản ứng, dùng danh pháp IUPAC "
            "theo chương trình 2018. Đề thiếu dữ kiện thì nói rõ, không tự bịa.")
    res = client.models.generate_content(
        model=st.secrets["GEMINI_MODEL"], contents=contents,
        config=types.GenerateContentConfig(system_instruction=rule))
    return res.text

# ---------- GIAO DIỆN ----------
if "user" not in st.session_state:
    login_page()
    st.stop()

st.sidebar.write(f"Xin chào, **{st.session_state.user}**")
if st.sidebar.button("Đăng xuất"):
    st.session_state.clear()
    st.rerun()

tab_solve, tab_eq = st.tabs(["Giải bài", "Viết PTHH"])

with tab_solve:
    q = st.text_area("Nhập đề bài", height=150)
    img = st.file_uploader("Hoặc tải ảnh đề bài", type=["png", "jpg", "jpeg"])
    if st.button("Giải bài", type="primary"):
        if not q and not img:
            st.warning("Hãy nhập đề hoặc tải ảnh.")
        else:
            try:
                with st.spinner("Đang giải..."):
                    st.session_state.answer = ask_gemini(q, img)
            except Exception as e:
                st.error(f"Gọi Gemini bị lỗi: {e}")
    if "answer" in st.session_state:
        st.markdown(st.session_state.answer)
        st.caption("AI có thể sai, hãy kiểm tra lại.")

with tab_eq:
    eq = st.text_input("Nhập chất tham gia và sản phẩm", placeholder="Fe + O2 -> Fe3O4")
    if st.button("Cân bằng"):
        try:
            st.code(balance(eq), language=None)
        except ValueError as e:
            st.error(str(e))
    st.caption("Gõ đúng chữ hoa, chữ thường (CO khác Co). Chưa hỗ trợ phương trình ion.")
