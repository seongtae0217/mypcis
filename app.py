import os
import sqlite3
from flask import Flask, render_template, g, request, redirect, url_for, session, send_from_directory
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from io import BytesIO  # 메모리 내 바이너리 데이터 처리를 위해 필요
from flask import send_file # 파일을 사용자에게 전송하기 위해 필요

# PDF 생성을 위한 reportlab 라이브러리
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors

app = Flask(__name__)
# 세션 유지를 위해 보안키를 고정합니다.
app.secret_key = 'political_science_fixed_key_999'
app.config['UPLOAD_FOLDER'] = 'uploads'
@app.before_request
def check_login():
    # 1. 예외 허용 경로 (이 경로들은 로그인이 없어도 접근 가능)
    allowed_endpoints = ['login', 'register', 'static']
    
    # 2. 현재 요청한 엔드포인트 확인
    curr_endpoint = request.endpoint
    
    # 3. 만약 엔드포인트를 찾을 수 없거나(None), 허용 목록에 없다면 로그인 체크
    if curr_endpoint is None or curr_endpoint not in allowed_endpoints:
        if 'user_id' not in session:
            # 즉시 로그인 페이지로 튕겨냄
            return redirect(url_for('login'))
        
if not os.path.exists(app.config['UPLOAD_FOLDER']):
    os.makedirs(app.config['UPLOAD_FOLDER'])

GRADE_POINT = {"A+": 4.5, "A0": 4.3, "A-": 4.0, "B+": 3.5, "B0": 3.3, "B-": 3.0, "C+": 2.5, "C0": 2.3, "C-": 2.0, "D+": 1.5, "D0": 1.3, "D-": 1.0, "F": 0.0, "P": None}

def get_db():
    if 'db' not in g:  # request 대신 g를 사용합니다.
        g.db = sqlite3.connect('univ.db', timeout=20, isolation_level=None)
        g.db.row_factory = sqlite3.Row
    return g.db

# 3. 요청이 끝나면 무조건 DB 연결을 닫도록 Flask 시스템에 등록합니다.
@app.teardown_appcontext
def close_db(error):
    db = g.pop('db', None)  # g에서 안전하게 db를 꺼내옵니다.
    if db is not None:
        db.close()

def init_db():
    with get_db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, password TEXT)")
        conn.execute('''CREATE TABLE IF NOT EXISTS profiles (
                        user_id INTEGER PRIMARY KEY, name TEXT, student_id TEXT, entry_date TEXT, 
                        photo TEXT, phone TEXT, email TEXT, affiliation TEXT,
                        major_start TEXT, major_college TEXT, major_dept TEXT, major_name TEXT,
                        multi_start TEXT, multi_college TEXT, multi_dept TEXT, multi_name TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS grades (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, 
                        year INTEGER, semester TEXT, title TEXT, type TEXT, credit INTEGER, grade TEXT, 
                        retake TEXT, filename TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS specs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, 
                        category TEXT, item_name TEXT, sub_info TEXT, points INTEGER,
                        spec_date TEXT, advisor TEXT)''')
        conn.commit()

# --- 1. 로그인/회원가입 (무한 로딩 및 DB 잠금 방지 로직) ---
@app.route('/login', methods=['GET', 'POST']) 
def login():
    if request.method == 'POST':
        conn = get_db()
        try:
            # JOIN 쿼리를 통해 사용자 정보와 프로필 이름을 한 번에 가져옴
            user = conn.execute(
                "SELECT u.*, p.name FROM users u LEFT JOIN profiles p ON u.id = p.user_id WHERE u.username=?", 
                (request.form['username'],)
            ).fetchone()
            
            if user and check_password_hash(user['password'], request.form['password']):
                session.clear() # 세션 꼬임 방지
                session['user_id'] = user['id']
                session['name'] = user['name'] if user['name'] else user['username']
                session.permanent = True # 세션 유지 강화
                return redirect(url_for('index'))
            else:
                return "<script>alert('아이디 또는 비밀번호를 확인하세요.'); location.href='/login';</script>"
        finally:
            # 성공하든 실패하든 반드시 DB 연결을 닫아 무한 로딩(Lock) 방지
            conn.close()
            
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        pw = generate_password_hash(request.form['password'])
        conn = get_db()
        try:
            cur = conn.cursor()
            # 1. 사용자 계정 생성
            cur.execute("INSERT INTO users (username, password) VALUES (?,?)", 
                        (request.form['username'], pw))
            uid = cur.lastrowid
            
            # 2. 프로필 정보 생성
            cur.execute("INSERT INTO profiles (user_id, name, student_id) VALUES (?,?,?)", 
                        (uid, request.form['name'], request.form['student_id']))
            
            conn.commit() # 데이터 확정
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            return "<script>alert('이미 존재하는 아이디입니다.'); history.back();</script>"
        finally:
            # 회원가입 완료 후에도 반드시 연결 종료
            conn.close()
            
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# --- 2. 대시보드 (차트 데이터 복구) ---
@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db()
    profile = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (session['user_id'],)).fetchone()
    grades = conn.execute("SELECT * FROM grades WHERE user_id = ? ORDER BY year ASC, semester ASC", (session['user_id'],)).fetchall()
    
    # 성적 통계
    is_multi = True if (profile and profile['multi_dept'] and profile['multi_dept'].strip()) else False
    total_earned = sum(r['credit'] for r in grades)
    major_earned = sum(r['credit'] for r in grades if r['type'] in ['전필', '전선'])
    multi_earned = sum(r['credit'] for r in grades if r['type'] in ['2전필', '2전선'])
    
    # 차트 가공
    sem_stats = {}
    for r in grades:
        key = f"{r['year']}-{r['semester']}"
        if key not in sem_stats: sem_stats[key] = {'pts': 0, 'credits': 0}
        pt = GRADE_POINT.get(r['grade'])
        if pt is not None:
            sem_stats[key]['pts'] += (r['credit'] * pt)
            sem_stats[key]['credits'] += r['credit']
    
    chart_labels = list(sem_stats.keys())
    chart_values = [round(v['pts']/v['credits'], 2) if v['credits'] > 0 else 0 for v in sem_stats.values()]
    
    # 졸업인증 요약
    specs = conn.execute("SELECT * FROM specs WHERE user_id = ?", (session['user_id'],)).fetchall()
    grad_total_points = sum(s['points'] for s in specs)

    return render_template('index.html', user=session['name'], profile=profile, is_multi=is_multi, 
                           total_earned=total_earned, grad_total_req=120, major_earned=major_earned, 
                           major_req=(36 if is_multi else 66), multi_earned=multi_earned, multi_req=(36 if is_multi else 0),
                           chart_labels=chart_labels, chart_values=chart_values, grad_total_points=grad_total_points)

# --- 3. 신상정보 수정 (라우트 복구) ---
@app.route('/profile_view')
def profile_view():
    if 'user_id' not in session: return redirect(url_for('login'))
    p = get_db().execute("SELECT * FROM profiles WHERE user_id = ?", (session['user_id'],)).fetchone()
    return render_template('profile_view.html', p=p)

@app.route('/profile_edit', methods=['GET', 'POST'])
def profile_edit():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db()
    if request.method == 'POST':
        file = request.files.get('photo')
        photo_name = request.form.get('old_photo', '') 
        if file and file.filename != '':
            photo_name = secure_filename(file.filename)
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], photo_name))
        
        data = (request.form['name'], request.form['student_id'], request.form['entry_date'], photo_name,
                request.form['phone'], request.form['email'], request.form['affiliation'], request.form['major_start'],
                request.form['major_college'], request.form['major_dept'], request.form['major_name'],
                request.form['multi_start'], request.form['multi_college'], request.form['multi_dept'], request.form['multi_name'],
                session['user_id'])
        conn.execute("""UPDATE profiles SET name=?, student_id=?, entry_date=?, photo=?, phone=?, email=?, affiliation=?, 
                        major_start=?, major_college=?, major_dept=?, major_name=?, multi_start=?, multi_college=?, 
                        multi_dept=?, multi_name=? WHERE user_id=?""", data)
        conn.commit()
        session['name'] = request.form['name']
        return redirect(url_for('profile_view'))
    p = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (session['user_id'],)).fetchone()
    return render_template('profile_edit.html', p=p)

# --- # --- 4. 성적 조회 (그룹 및 개별 필터 통합 버전) ---
@app.route('/view_grade')
def view_grade():
    # 세션 확인: 로그인하지 않은 사용자는 로그인 페이지로 리다이렉트합니다.
    if 'user_id' not in session: 
        return redirect(url_for('login'))
    
    # URL 파라미터(Query String)로부터 필터 값을 가져옵니다.
    f_year = request.args.get('f_year')
    f_sem = request.args.get('f_sem')
    f_type = request.args.get('f_type')
    
    conn = get_db()
    
    # 기본 SQL 쿼리 설정: 해당 사용자의 데이터만 가져오도록 고정합니다.
    query = "SELECT * FROM grades WHERE user_id = ?"
    params = [session['user_id']]
    
    # 1. 학년도 필터 (입력값이 있을 때만 작동)
    if f_year and f_year.strip():
        query += " AND year = ?"
        params.append(f_year)
    
    # 2. 학기 필터 (선택값이 있을 때만 작동)
    if f_sem and f_sem.strip():
        query += " AND semester = ?"
        params.append(f_sem)

    # 3. 이수구분 그룹 및 개별 필터 로직
    if f_type and f_type.strip():
        # '전공' 그룹 선택 시: 전필과 전선을 모두 포함
        if f_type == "전공":
            query += " AND type IN ('전필', '전선')"
        # '2전공' 그룹 선택 시: 2전필과 2전선을 모두 포함
        elif f_type == "2전공":
            query += " AND type IN ('2전필', '2전선')"
        # '교양' 그룹 선택 시: 교필과 교선을 모두 포함
        elif f_type == "교양":
            query += " AND type IN ('교필', '교선')"
        # 그 외 개별 항목(전필, 교선 등) 선택 시
        else:
            query += " AND type = ?"
            params.append(f_type)
        
    # 최신 성적부터 보이도록 정렬 순서 추가
    query += " ORDER BY year DESC, semester DESC"
    
    # DB에서 필터링된 결과 조회
    rows = conn.execute(query, params).fetchall()
    
    # --- 성적 요약 통계 계산 (현재 조회된 데이터 기준) ---
    total_pts, gpa_credits, earned_credits = 0, 0, 0
    type_credits = {"전필": 0, "전선": 0, "2전필": 0, "2전선": 0, "교필": 0, "교선": 0}
    
    for r in rows:
        earned_credits += r['credit'] # 총 취득학점 합산
        
        # 이수구분별 학점 합산
        if r['type'] in type_credits: 
            type_credits[r['type']] += r['credit']
            
        # GPA(평균평점) 계산을 위한 포인트 합산 (P 학점 제외)
        pt = GRADE_POINT.get(r['grade'])
        if pt is not None: 
            total_pts += (r['credit'] * pt)
            gpa_credits += r['credit']
            
    # 최종 결과를 HTML 템플릿으로 전달
    return render_template('view_grade.html', 
                           grades=rows, 
                           gpa=round(total_pts/gpa_credits, 2) if gpa_credits > 0 else 0, 
                           total_credits=earned_credits, 
                           type_credits=type_credits)

@app.route('/download_pdf')
def download_pdf():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    # 1. 데이터 조회 (사용자 정보 및 성적)
    user_id = session['user_id']
    f_year = request.args.get('f_year')
    f_sem = request.args.get('f_sem')
    f_type = request.args.get('f_type')
    
    conn = get_db()
    
    # 사용자 상세 정보 가져오기 (users 테이블에 name, username 정보가 있다고 가정)
    user_info = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    
    query = "SELECT year, semester, title, type, credit, grade FROM grades WHERE user_id = ?"
    params = [user_id]
    
    # 필터 로직
    if f_year and f_year.strip():
        query += " AND year = ?"; params.append(f_year)
    if f_sem and f_sem.strip():
        query += " AND semester = ?"; params.append(f_sem)
    if f_type and f_type.strip():
        if f_type == "전공": query += " AND type IN ('전필', '전선')"
        elif f_type == "2전공": query += " AND type IN ('2전필', '2전선')"
        elif f_type == "교양": query += " AND type IN ('교필', '교선')"
        else: query += " AND type = ?"; params.append(f_type)
    
    rows = conn.execute(query + " ORDER BY year ASC, semester ASC", params).fetchall()

    # --- 통계 계산 ---
    total_pts, gpa_credits, earned_credits = 0, 0, 0
    for r in rows:
        earned_credits += r['credit']
        pt = GRADE_POINT.get(r['grade'])
        if pt is not None: 
            total_pts += (r['credit'] * pt)
            gpa_credits += r['credit']
    gpa = round(total_pts/gpa_credits, 2) if gpa_credits > 0 else 0

    # 2. PDF 생성 설정
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=50, rightMargin=50, topMargin=50, bottomMargin=50)
    elements = []
    
    # 폰트 설정 (Windows 기준)
    font_path = "C:/Windows/Fonts/malgun.ttf" 
    font_path_bd = "C:/Windows/Fonts/malgunbd.ttf"
    pdfmetrics.registerFont(TTFont('Malgun', font_path))
    pdfmetrics.registerFont(TTFont('MalgunBD', font_path_bd))

    styles = getSampleStyleSheet()
    title_style = styles['Title']
    title_style.fontName = 'MalgunBD'
    
    # (1) 문서 제목
    elements.append(Paragraph("성 적 증 명 서", title_style))
    elements.append(Paragraph("<br/><br/>", styles['Normal']))

    # (2) 학생 정보 데이터 매핑
    from datetime import datetime
    today = datetime.now().strftime('%Y. %m. %d')
    
    # DB에 저장된 실제 데이터 사용 (없을 경우 세션이나 기본값)
    user_name = user_info['name'] if 'name' in user_info.keys() else session.get('name', '-')
    student_no = user_info['username'] if 'username' in user_info.keys() else '-'
    dept_name = "정치외교학과" # 학과 정보가 DB에 있다면 user_info['dept'] 등으로 교체 가능

    info_data = [
        ['성 명', user_name, '학 번', student_no],
        ['소 속', dept_name, '발급일', today]
    ]
    
    info_table = Table(info_data, colWidths=[60, 180, 60, 180])
    info_table.setStyle(TableStyle([
        ('FONTNAME', (0,0), (-1,-1), 'Malgun'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.grey),
        ('BACKGROUND', (0,0), (0,-1), colors.whitesmoke),
        ('BACKGROUND', (2,0), (2,-1), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTSIZE', (0,0), (-1,-1), 10),
    ]))
    elements.append(info_table)
    elements.append(Paragraph("<br/>", styles['Normal']))

    # (3) 성적 요약 (백분율 제외)
    summary_data = [['총 취득학점', '평균평점 (GPA)']]
    summary_data.append([f"{earned_credits} 학점", f"{gpa} / 4.5"])
    
    sum_table = Table(summary_data, colWidths=[240, 240])
    sum_table.setStyle(TableStyle([
        ('FONTNAME', (0,0), (-1,-1), 'MalgunBD'),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('GRID', (0,0), (-1,-1), 1, colors.black),
        ('BACKGROUND', (0,0), (-1,0), colors.lightgrey),
        ('FONTSIZE', (0,1), (-1,1), 14),
    ]))
    elements.append(sum_table)
    elements.append(Paragraph("<br/><br/>", styles['Normal']))

    # (4) 상세 성적 테이블
    data = [['학년도', '학기', '교과목명', '이수구분', '학점', '등급']]
    for r in rows:
        data.append([str(r['year']), r['semester'], r['title'], r['type'], str(r['credit']), r['grade']])

    grade_table = Table(data, colWidths=[50, 60, 200, 60, 40, 40], repeatRows=1)
    grade_table.setStyle(TableStyle([
        ('FONTNAME', (0,0), (-1,-1), 'Malgun'),
        ('FONTSIZE', (0,0), (-1,-1), 9),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2c3e50')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.whitesmoke])
    ]))
    elements.append(grade_table)

    # (5) 하단 문구
    elements.append(Paragraph("<br/><br/><br/>", styles['Normal']))
    footer_style = styles['Normal']
    footer_style.fontName = 'Malgun'
    footer_style.alignment = 1
    elements.append(Paragraph("위의 사실을 증명함", footer_style))
    elements.append(Paragraph("<br/>", styles['Normal']))
    elements.append(Paragraph("<b>○○대학교 총장</b>", footer_style))

    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, mimetype='application/pdf', as_attachment=True, download_name=f"transcript_{student_no}.pdf")

# --- 5. 졸업인증 (수정 기능 및 내규 반영) ---
@app.route('/view_spec')
def view_spec():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db()
    specs = conn.execute("SELECT * FROM specs WHERE user_id = ? ORDER BY spec_date DESC", (session['user_id'],)).fetchall()
    total_points = sum(s['points'] for s in specs)
    has_foreign_req = any(s['category'] == '외국어능력' and s['points'] >= 150 for s in specs)
    is_employed = any(s['category'] == '취업' for s in specs)
    can_graduate = total_points >= 1000 and (has_foreign_req or is_employed)
    return render_template('view_spec.html', specs=specs, total_points=total_points, can_graduate=can_graduate, has_foreign_req=has_foreign_req, is_employed=is_employed)

@app.route('/input_spec')
def input_spec():
    if 'user_id' not in session: return redirect(url_for('login'))
    return render_template('input_spec.html')

@app.route('/insert_spec', methods=['POST'])
def insert_spec():
    if 'user_id' not in session: return redirect(url_for('login'))
    with get_db() as conn:
        conn.execute("INSERT INTO specs (user_id, category, item_name, sub_info, points, spec_date, advisor) VALUES (?,?,?,?,?,?,?)",
                    (session['user_id'], request.form['category'], request.form['item_name'], request.form['sub_info'], int(request.form['points']), request.form['spec_date'], request.form.get('advisor', '')))
        conn.commit()
    return redirect(url_for('view_spec'))

@app.route('/edit_spec/<int:id>', methods=['GET', 'POST'])
def edit_spec(id):
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db()
    if request.method == 'POST':
        conn.execute("UPDATE specs SET category=?, item_name=?, sub_info=?, points=?, spec_date=?, advisor=? WHERE id=? AND user_id=?",
                    (request.form['category'], request.form['item_name'], request.form['sub_info'], int(request.form['points']), request.form['spec_date'], request.form.get('advisor', ''), id, session['user_id']))
        conn.commit()
        return redirect(url_for('view_spec'))
    spec = conn.execute("SELECT * FROM specs WHERE id=? AND user_id=?", (id, session['user_id'])).fetchone()
    return render_template('edit_spec.html', s=spec)
# --- 졸업인증 삭제 기능 (404 에러 해결) ---
@app.route('/delete_spec/<int:id>')
def delete_spec(id):
    # 로그인 여부 확인
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    with get_db() as conn:
        # 보안을 위해 'user_id' 조건을 넣어 본인 데이터만 삭제하게 합니다.
        conn.execute("DELETE FROM specs WHERE id = ? AND user_id = ?", (id, session['user_id']))
        conn.commit()
    
    # 삭제 후 목록 페이지로 새로고침
    return redirect(url_for('view_spec'))

# --- 6. 포트폴리오 (라우트 복구) ---
@app.route('/input_portfolio')
def input_portfolio():
    if 'user_id' not in session: return redirect(url_for('login'))
    subjects = get_db().execute("SELECT * FROM grades WHERE user_id = ?", (session['user_id'],)).fetchall()
    return render_template('input_portfolio.html', subjects=subjects)

@app.route('/portfolio')
def portfolio():
    if 'user_id' not in session: return redirect(url_for('login'))
    files = get_db().execute("SELECT * FROM grades WHERE user_id = ? AND filename != ''", (session['user_id'],)).fetchall()
    return render_template('portfolio.html', files=files)

@app.route('/upload_portfolio', methods=['POST'])
def upload_portfolio():
    if 'user_id' not in session: return redirect(url_for('login'))
    sid, f = request.form.get('subject_id'), request.files.get('portfolio_file')
    if f and sid:
        fname = secure_filename(f.filename)
        f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
        with get_db() as conn:
            conn.execute("UPDATE grades SET filename = ? WHERE id = ? AND user_id = ?", (fname, sid, session['user_id']))
            conn.commit()
    return redirect(url_for('portfolio'))

@app.route('/input_grade')
def input_grade():
    if 'user_id' not in session: return redirect(url_for('login'))
    return render_template('input_grade.html')

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

if __name__ == '__main__':
    with app.app_context(): # 'g' 상자를 미리 사용할 수 있게 준비합니다.
        init_db()
    app.run(debug=True, port=8888)
