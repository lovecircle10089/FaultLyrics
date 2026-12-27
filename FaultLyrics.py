import sys,re,time,asyncio,threading,bisect,json,math
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import urlencode
from PySide6.QtCore import Qt,QTimer,QPointF,QRectF,Signal
from PySide6.QtWidgets import QApplication,QWidget,QVBoxLayout,QLabel,QPushButton,QCheckBox,QSpinBox,QFileDialog,QMessageBox
from PySide6.QtGui import QPainter,QFont,QFontMetricsF,QPainterPath,QColor,QPen
from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager,GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status
clock=time.monotonic

def parse(raw):
    out={}; offset=re.search(r'\[offset:([+-]?\d+)\]',raw,re.I)
    for row in raw.splitlines():
        stamps=list(re.finditer(r'\[(\d+):(\d+(?:\.\d+)?)\]',row))
        for s in stamps:
            t=int(s[1])*60+float(s[2])-(int(offset[1])/1000 if offset else 0)
            text=row[stamps[-1].end():].strip()
            if not out.get(t):out[t]=text
    return sorted(out.items()) if any(out.values()) else []

def title_key():
    import ctypes as c
    user=c.windll.user32
    buf=c.create_unicode_buffer(1024)
    h=0
    while True:
        h=user.FindWindowExW(0,h,'OrpheusBrowserHost',None)
        if not h:return None
        user.GetWindowTextW(h,buf,len(buf))
        if ' - ' in buf.value:
            return tuple(buf.value.rsplit(' - ',1))

def identify(app):
    name=norm(app)
    if any(x in name for x in ('qqmusic','qq音乐','tencentmusic')):return 1
    if any(x in name for x in ('cloudmusic','neteasemusic','网易云音乐')):return 2
    if any(x in name for x in ('spotify','kugou','kuwo','applemusic','zunemusic','foobar2000','musicbee','aimp','酷狗','酷我')):return 3
    return 0

def qq_title():
    import ctypes as c,psutil
    u=c.windll.user32
    ids={p.pid for p in psutil.process_iter(['name']) if (p.info['name'] or '').lower() in ('qqmusic.exe','qqmusicplayer.exe')}
    if not ids:return None
    hits=[]
    @c.WINFUNCTYPE(c.c_int,c.c_void_p,c.c_void_p)
    def visit(hwnd,_):
        h=c.c_void_p(hwnd);pid=c.c_ulong()
        u.GetWindowThreadProcessId(h,c.byref(pid))
        if pid.value not in ids:return 1
        buf=c.create_unicode_buffer(512)
        u.GetWindowTextW(h,buf,len(buf))
        text=re.sub(r'^(?:QQ音乐|QQMusic)\s*[-|:]\s*|\s*[-|]\s*(?:QQ音乐|QQMusic)$','',buf.value.strip(),flags=re.I)
        if ' - ' in text:
            parts=tuple(s.strip() for s in text.rsplit(' - ',1))
            if all(parts):hits.append(parts)
        return 1
    u.EnumWindows(visit,0)
    return hits[0] if hits else None

def title_watch(ui):
    while True:
        try:
            mode=ui.playerMode
            qq=qq_title() if mode in (0,1) else None
            net=title_key() if mode in (0,2) else None
            ui.titleSignal.emit((mode,qq,net))
        except Exception:pass
        time.sleep(.35 if mode!=3 or clock()<ui.sessionUntil else .85)

def select_session(manager,mode):
    current=manager.get_current_session()
    if mode==3:return current
    ranked=[]
    for s in manager.get_sessions():
        try:
            app=s.source_app_user_model_id;kind=identify(app)
            if not kind or mode and kind!=mode:continue
            ranked.append(((s.get_playback_info().playback_status==Status.PLAYING,bool(current and current.source_app_user_model_id==app)),s))
        except Exception:continue
    return max(ranked,key=lambda pair:pair[0])[1] if ranked else None

async def watch(ui):
    import winrt.runtime
    winrt.runtime.init_apartment(winrt.runtime.ApartmentType.MULTI_THREADED)
    while True:
        try:
            manager=await Manager.request_async()
            while True:
                mode=ui.playerMode
                session=select_session(manager,mode)
                if session:
                    m=await session.try_get_media_properties_async();info=session.get_playback_info()
                    playing=info.playback_status==Status.PLAYING;rate=info.playback_rate or 1
                    pos=end=0
                    try:
                        tl=session.get_timeline_properties();pos=tl.position.total_seconds();end=tl.end_time.total_seconds()
                        if playing and tl.last_updated_time.year>2000:
                            delta=time.time()-tl.last_updated_time.timestamp()
                            try:
                                if 0<=delta<end:pos+=delta*rate
                            except Exception:pass
                    except Exception:pass
                    if m and m.title:
                        ui.media.emit((mode,session.source_app_user_model_id,((m.title.strip(),(m.artist or '').strip()),max(0,min(pos,end)),end,playing,rate)))
                await asyncio.sleep(.32)
        except Exception as e:
            ui.media.emit('媒体会话不可用：'+str(e)[:70]);await asyncio.sleep(3)

def norm(s):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFKC',s or '').casefold() if c.isalnum())

def singers(s):
    return {norm(x) for x in re.split(r'[/,，、;；&]|\s+(?:feat\.?|ft\.?|and)\s+',s or '',flags=re.I) if norm(x)}

def candidates(key,alive):
    from urllib.error import HTTPError
    title,artist=key
    base=re.sub(r'\s*[（(【\[].*?[）)】\]]','',title).strip() or title
    names=[v.strip() for v in re.split(r'[/、,，;；]',artist) if v.strip()]
    queries=[dict(track_name=title,artist_name=artist)]
    queries.extend(dict(track_name=base,artist_name=v) for v in names[:2])
    queries.append(dict(track_name=base))
    found=[];seen=set();plain=False;failed=False;instrumental=False
    for query in dict.fromkeys(urlencode(q) for q in queries):
        if not alive():break
        try:
            req=Request('https://lrclib.net/api/search?'+query,headers={'User-Agent':'FaultLyrics/11 (Windows desktop lyrics)'})
            with urlopen(req,timeout=6) as r:items=json.load(r)
            if not isinstance(items,list):raise ValueError()
        except HTTPError as e:
            failed=e.code!=404
            if e.code==429:break
            continue
        except Exception:
            failed=True;continue
        for item in items:
            if not isinstance(item,dict):continue
            name=item.get('trackName') or '';who=item.get('artistName') or ''
            exact=norm(title)==norm(name)
            if not exact and not norm(name).startswith(norm(base)):continue
            same=bool(norm(artist) and (norm(artist)==norm(who) or singers(artist)&singers(who)))
            if not same and not exact:continue
            rows=parse(item.get('syncedLyrics') or '')
            if not rows:
                if same and exact:
                    plain|=bool(item.get('plainLyrics'));instrumental|=bool(item.get('instrumental'))
                continue
            try:duration=int(float(item.get('duration') or 0))
            except (ValueError,TypeError,OverflowError):continue
            mark=(name,who,duration,tuple(rows))
            if mark in seen:continue
            seen.add(mark);found.append((exact and same,duration,name,who,item.get('albumName') or '',rows))
        if any(x[0] for x in found):break
    reason='网络或歌词服务异常，请重试' if failed else '仅找到纯文本，无时间戳' if plain else '曲库标记为纯音乐' if instrumental else '未找到同步歌词，可载入本地 LRC'
    return found,reason

def ncm_candidates(key,alive,preview=lambda rows:None):
    def get(path,**params):
        with urlopen('https://music.163.com/api/'+path+'?'+urlencode(params),timeout=6) as response:
            obj=json.load(response)
        if obj.get('code')!=200:raise OSError('服务未返回数据')
        return obj
    title,artist=key;matches={};found=[];failed=False
    for query in dict.fromkeys([(title+' '+artist.split('/')[0]).strip(),title]):
        if not alive():return [],''
        try: songs=(get('search/get/web',s=query,type=1,limit=20,offset=0).get('result') or {}).get('songs') or []
        except Exception:failed=True;continue
        for song in songs:
            name=song.get('name') or '';who='/'.join(a['name'] for a in song.get('artists',[]))
            same=bool(singers(artist)&singers(who) or (norm(artist) and norm(artist)==norm(who)))
            exact=norm(name)==norm(title)
            if not exact and not (same and norm(name).startswith(norm(title))):continue
            sid=int(song['id']);album=(song.get('album') or {}).get('name','')
            matches[sid]=(same and exact,(song.get('duration') or 0)/1000,name,who,f'{album} · 网易云 {sid}')
        if any(x[0] for x in matches.values()):break
    from concurrent.futures import as_completed
    def load(sid,meta):
        if not alive():return None
        data=get('song/lyric',id=sid,lv=1,kv=1,tv=-1)
        rows=parse((data.get('lrc') or {}).get('lyric') or '')
        return (*meta,rows) if len(rows)>1 and not data.get('nolyric') else None
    jobs=[workers.submit(load,sid,meta) for sid,meta in sorted(matches.items(),key=lambda pair:not pair[1][0])[:4] if alive()]
    for job in as_completed(jobs):
        try:
            if not alive():break
            item=job.result()
        except Exception:failed=True;continue
        if not item:continue
        found.append(item)
        if len(found)==1:preview(found.copy())
    reason='网易云请求异常，请重试' if failed else '网易云未提供同步歌词，可切换 LRCLIB' if matches else '网易云未找到对应歌曲，可切换 LRCLIB'
    return found,reason

from concurrent.futures import ThreadPoolExecutor
workers=ThreadPoolExecutor(max_workers=4)

def fetch(ui,key,token,source):
    alive=lambda:ui.token==token
    def preview(rows):
        if alive():ui.result.emit(token,(rows,'preview'))
    try:result=ncm_candidates(key,alive,preview) if source==0 else candidates(key,alive)
    except Exception:result=([],'歌词数据解析失败，请重试')
    if ui.token==token:ui.result.emit(token,result)

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QDialog

class AreaPicker(QDialog):
    def __init__(self,screen):
        super().__init__(None,Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground);self.setCursor(Qt.CrossCursor)
        self.setGeometry(screen.geometry());self.anchor=None;self.selection=QRect()
    def mousePressEvent(self,e):
        if e.button()==Qt.RightButton:self.reject();return
        self.anchor=e.position().toPoint();self.selection=QRect();self.update()
    def mouseMoveEvent(self,e):
        if self.anchor is None:return
        a,b=self.anchor,e.position().toPoint()
        self.selection=QRect(min(a.x(),b.x()),min(a.y(),b.y()),abs(a.x()-b.x())+1,abs(a.y()-b.y())+1).intersected(self.rect())
        self.update()
    def mouseReleaseEvent(self,e):
        if self.anchor is None or e.button()!=Qt.LeftButton:return
        self.mouseMoveEvent(e);self.anchor=None
        if self.selection.width()>=100 and self.selection.height()>=60:self.accept()
    def paintEvent(self,e):
        p=QPainter(self);p.fillRect(self.rect(),QColor(8,10,20,115));r=self.selection
        for num,old in enumerate(getattr(self,'existing',[]),1):
            p.setPen(QPen(QColor('#77ddd5'),2));p.drawRect(old);p.drawText(old,Qt.AlignCenter,str(num))
        if r.isValid():
            p.setCompositionMode(QPainter.CompositionMode_Source);p.fillRect(r,QColor(10,10,20,12))
            p.setPen(QPen(QColor('#ff7777'),2));p.drawRect(r)
        label=f'拖动框选 · 至少 100 × 60 · Esc 取消     {r.width()} × {r.height()}'
        box=QRect((self.width()-440)//2,18,440,40);p.fillRect(box,QColor('#191921'))
        p.setPen(Qt.white);p.drawText(box,Qt.AlignCenter,label);p.end()

class Layer(QWidget):
    def __init__(self):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.WindowTransparentForInput|Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground);self.setAttribute(Qt.WA_ShowWithoutActivating);self.frame=None
    def paintEvent(self,event):
        if not self.frame:return
        for item in getattr(self,'frames',None) or [self.frame]:self.drawLine(item)
    def drawLine(self,item):
        text,i,age,left=item
        from random import Random
        zone=self.zones[(i-10000)//9] if i>=10000 else self.zones[i%len(self.zones)]
        w,h=zone.width(),zone.height();tilt,spread,shake=self.controls
        rough=self.rough;zoom=self.zoom
        boost=getattr(self,'boost',0)
        key=(text,i,w,h,tilt,spread,shake,rough,zoom,boost,self.typeface)
        if not hasattr(self,'cache'):self.cache={}
        if key in self.cache:self.origin,self.glyphs=self.cache[key]
        else:
            rng=Random(i*937+len(text));angle=tilt*rng.uniform(.57,1)*(-1 if i%2==0 else 1)
            c,s=abs(math.cos(math.radians(angle))),abs(math.sin(math.radians(angle)))
            f=QFont(self.typeface[0]);f.setBold(self.typeface[1]);f.setPixelSize(72);fm=QFontMetricsF(f)
            from PySide6.QtGui import QTransform
            widths=[fm.horizontalAdvance(ch)+5+(rng.uniform(3,10)-5)*rough for ch in text];x=-sum(widths)/2
            paths=[];bounds=QRectF()
            for ch,step in zip(text,widths):
                path=QPainterPath();path.addText(QPointF(-fm.horizontalAdvance(ch)/2,(fm.ascent()-fm.descent())/2),f,ch)
                tr=QTransform();tr.translate(x+step/2,rng.uniform(-9,9)*rough);tr.rotate(rng.uniform(-9,9)*rough);size=1+rng.uniform(-.07,.06)*rough;tr.scale(size,size)
                path=tr.map(path);x+=step
                if path.isEmpty():continue
                bounds=bounds.united(path.boundingRect());paths.append(path)
            bw,bh=bounds.width(),bounds.height();rw=c*bw+s*bh;rh=s*bw+c*bh
            factor=rng.uniform(.056,.088)
            if boost:
                length=max(1,sum(ch.isalnum() for ch in text))
                factor=.072*(1+boost*max(0,13-length)/12)
            margin=30 if boost else 0
            pad=min(42+2*shake,min(w,h)*.15);baseHeight=max(h,self.screen().availableGeometry().height())
            scale=min(zoom*baseHeight*factor/72,(w-2*pad)/max(1,rw+margin),(h-2*pad)/max(1,rh+margin))
            dx,dy=[(-1,-1),(1,1),(-1,1),(1,-1),(0,-1),(1,0),(-1,0),(0,1)][i%8]
            def loc(side,room):return room*spread*.005*(side*rng.uniform(.56,.99) if side else rng.uniform(-.22,.22))
            self.origin=QPointF(w/2+loc(dx,w-2*pad-rw*scale),h/2+loc(dy,h-2*pad-rh*scale))
            self.glyphs=paths,angle,scale,bounds.center()
            if len(self.cache)>=12:self.cache.pop(next(iter(self.cache)))
            self.cache[key]=self.origin,self.glyphs
        paths,angle,scale,center=self.glyphs
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing);p.setClipRect(zone);p.translate(zone.topLeft())
        p.translate(self.origin);p.rotate(angle);p.scale(scale,scale);p.translate(-center)
        noise=Random(i*773+int(age*18));ink=getattr(self,'ink',None) or QColor(['#fff2df','#f35448','#ffd8c5','#fff2df'][i%4])
        n=len(paths);step=min(.115,.34*(age+left)/max(1,n));fade=max(.001,step*.95)
        total=age+left
        remaining=left-min(self.gap,total*.5)
        interval=min(self.duration,max(0,total*.6-(left-remaining)))/max(1,n)
        for j,path in enumerate(paths):
            if remaining<=0:break
            outgoing=(remaining-interval*(n-1-j))/interval if interval else 1
            # Consume the same jitter samples even after a letter has vanished.
            nx,ny=noise.uniform(-1,1),noise.uniform(-1,1)
            soft=self.enhanced and self.soft
            if soft and interval:
                blend=min(4,n)
                stride=interval*n/(n-1+blend)
                outgoing=(remaining/stride-(n-1-j))/blend
            if outgoing<=0:continue
            progress=max(0,1-outgoing) if self.enhanced and not soft else 0
            cut=max(0,min(1,(progress-.27)/.63))
            enter=max(0,min(1,(age-step*j)/fade))
            a=min(enter,1-cut**3 if self.enhanced and not soft else outgoing)
            d=1-enter if soft else 1-a
            if not a:continue
            amp=shake*(.78+.22*math.sin(age*11+j)+d*.45)
            p.save();p.setOpacity(a*a*(3-2*a));p.translate((nx*amp+math.sin(j*23)*d*9)/scale,(ny*amp+d*math.cos(j*11)*12)/scale)
            if progress>0:
                pivot=path.boundingRect().center();pulse=math.sin(min(1,progress/.55)*math.pi)
                p.translate(pivot);p.translate(6*pulse*math.sin(progress*19),-4*pulse)
                p.scale(1+.12*pulse-.9*cut,1+.08*pulse-.45*cut);p.translate(-pivot)
                p.save();p.translate(-8*pulse,2);p.fillPath(path,QColor(192,32,38,165));p.restore()
            p.strokePath(path,QPen(QColor(24,0,0,115),13,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.strokePath(path,QPen(QColor('#100708'),7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.save();p.translate(2+d*5,2);p.fillPath(path,QColor('#9c151b'));p.restore();p.fillPath(path,ink);p.restore()
        p.end()

class Panel(QWidget):
    media=Signal(object);result=Signal(int,object)
    def __init__(self):
        super().__init__();self.setWindowTitle('失序频段  /  Fault Lyrics');self.resize(430,380)
        self.setStyleSheet('QWidget{background:#15151c;color:#ede9df;font:15px "Microsoft YaHei"} QPushButton,QSpinBox{background:#2a2935;border:1px solid #484554;padding:8px} QPushButton:hover{border-color:#fa5864}')
        self.layer=Layer();self.key=None;self.rows=[];self.token=0;self.data=None;self.note='';self.demoStart=clock();self.error='等待媒体会话';self.manual=False
        box=QVBoxLayout(self);box.setContentsMargins(22,20,22,22);box.setSpacing(12)
        from PySide6.QtWidgets import QHBoxLayout,QColorDialog
        title=QLabel('失序频段   /   08');title.setStyleSheet('font-size:23px;font-weight:bold;color:#ff6571');box.addWidget(title)
        from PySide6.QtWidgets import QDoubleSpinBox
        box.setSpacing(6)
        sizes=QHBoxLayout();box.addLayout(sizes)
        self.zoom=QSpinBox();self.rough=QSpinBox()
        for field,label,low,high,value in [(self.zoom,'字幕大小 ',30,220,100),(self.rough,'不整齐度 ',0,100,30)]:
            field.setRange(low,high);field.setSingleStep(5);field.setValue(value);field.setPrefix(label);field.setSuffix('%');sizes.addWidget(field)
        mix=QHBoxLayout();box.addLayout(mix)
        self.split=QCheckBox('逗号分句');self.split.setChecked(True);mix.addWidget(self.split)
        self.count=QSpinBox();self.count.setRange(1,8);self.count.setValue(8);self.count.setPrefix('同屏上限 ');self.count.setSuffix(' 句');mix.addWidget(self.count)
        self.tail=QDoubleSpinBox();self.tail.setRange(0,8);self.tail.setDecimals(1);self.tail.setSingleStep(.1);self.tail.setValue(1.6);self.tail.setPrefix('续留 ');self.tail.setSuffix(' 秒');mix.addWidget(self.tail)
        self.count.valueChanged.connect(lambda v:self.tail.setEnabled(v>1))
        timing=QHBoxLayout();box.addLayout(timing)
        self.enhance=QCheckBox('强化逐字消失');box.addWidget(self.enhance)
        self.enhance.toggled.connect(lambda on:setattr(self.layer,'enhanced',on));self.enhance.setChecked(True)
        self.layer.duration=1.8;self.layer.gap=0.0
        for attr,label,default in [('duration','逐字消失时长 ',1.8),('gap','提前消失 ',0.0)]:
            field=QDoubleSpinBox();field.setRange(0,10);field.setDecimals(1);field.setSingleStep(.1);field.setSuffix(' 秒');field.setPrefix(label);field.setValue(default)
            field.valueChanged.connect(lambda v,k=attr:setattr(self.layer,k,v));timing.addWidget(field)
        colors=QHBoxLayout();box.addLayout(colors);pick=QPushButton('选择颜色');reset=QPushButton('恢复轮换色');self.alpha=QSpinBox()
        for control in (pick,reset,self.alpha):colors.addWidget(control)
        def apply_color(color):
            self.layer.ink=color;pick.setText(color.name() if color else '选择颜色');pick.setStyleSheet('border-bottom:4px solid '+color.name() if color else '')
        def choose():
            color=QColorDialog.getColor(getattr(self.layer,'ink',None) or QColor('#fff2df'),self,'歌词颜色')
            if color.isValid():apply_color(color)
        pick.clicked.connect(choose);reset.clicked.connect(lambda:apply_color(None))
        self.alpha.setRange(10,100);self.alpha.setPrefix('不透明度 ');self.alpha.setSuffix('%');self.alpha.setSingleStep(5);self.alpha.valueChanged.connect(lambda v:self.layer.setWindowOpacity(v/100));self.alpha.setValue(70)
        self.label=QLabel();self.label.setWordWrap(True);self.label.setTextFormat(Qt.PlainText);box.addWidget(self.label)
        self.demo=QCheckBox('循环演示 · 取消勾选跟随网易云');self.demo.setChecked(True);box.addWidget(self.demo)
        self.net=QCheckBox('自动匹配歌词 · 向 LRCLIB 发送歌名和歌手');box.addWidget(self.net);self.net.toggled.connect(self.lookup)
        b=QPushButton('为当前歌曲载入本地 LRC');box.addWidget(b);b.clicked.connect(self.load)
        self.tilt=QSpinBox();self.tilt.setRange(0,55);self.tilt.setValue(32);self.tilt.setPrefix('最大倾角   ');self.tilt.setSuffix(' °');box.addWidget(self.tilt)
        self.spread=QSpinBox();self.spread.setRange(0,100);self.spread.setValue(96);self.spread.setPrefix('屏幕分布范围   ');self.spread.setSuffix(' %');box.addWidget(self.spread)
        self.shake=QSpinBox();self.shake.setRange(0,10);self.shake.setValue(4);self.shake.setPrefix('逐字抖动   ');self.shake.setSuffix(' px');box.addWidget(self.shake)
        self.shift=QSpinBox();self.shift.setRange(-30000,30000);self.shift.setSingleStep(100);self.shift.setPrefix('歌词提前   ');self.shift.setSuffix(' ms');box.addWidget(self.shift)
        from PySide6.QtWidgets import QTabWidget,QAbstractSpinBox
        duration,gap=timing.itemAt(0).widget(),timing.itemAt(1).widget()
        def detach(layout):
            while layout.count():
                item=layout.takeAt(0)
                if item.layout():detach(item.layout())
        detach(box)
        self.setStyleSheet('''QWidget{background:#15151b;color:#edeaf0;font:14px "Microsoft YaHei"}
        QTabWidget::pane{border:1px solid #353541;border-radius:8px}
        QTabBar::tab{padding:10px 32px;color:#adaab9;border-bottom:2px solid transparent}
        QTabBar::tab:selected{color:#ff8686;border-color:#ff686f;background:#29232c}
        QPushButton,QAbstractSpinBox{background:#252531;border:1px solid #41414e;border-radius:5px;min-height:30px;padding:1px 8px}
        QPushButton:hover,QAbstractSpinBox:focus{border-color:#ff747d}
        QWidget:disabled{color:#807f8d} QCheckBox{spacing:8px;min-height:25px}
        QLabel#hint{color:#aaa9bc;font-size:13px} QLabel#section{color:#ff898c;font-weight:bold}''')
        box.setSpacing(12);self.resize(466,560)
        header=QHBoxLayout();box.addLayout(header);title.setText('失序频段');header.addWidget(title);header.addStretch();self.demo.setText('循环演示');header.addWidget(self.demo)
        self.label.setMaximumHeight(64);box.addWidget(self.label)
        self.tabs=QTabWidget();box.addWidget(self.tabs,1)
        def page(name):
            widget=QWidget();self.tabs.addTab(widget,name);layout=QVBoxLayout(widget);layout.setContentsMargins(18,16,18,16);layout.setSpacing(10);return layout
        def note(layout,text,kind='section'):
            label=QLabel(text);label.setObjectName(kind);label.setWordWrap(True);layout.addWidget(label)
        def row(layout,label,field):
            line=QHBoxLayout();layout.addLayout(line);line.addWidget(QLabel(label));line.addStretch();field.setPrefix('');field.setFixedWidth(138);field.setAlignment(Qt.AlignCenter);line.addWidget(field)
        playback=page('播放');appearance=page('外观');motion=page('动画')
        from PySide6.QtWidgets import QComboBox
        note(playback,'歌词来源');self.net.setText('自动匹配歌词')
        sources=QHBoxLayout();playback.addLayout(sources);sources.addWidget(self.net);sources.addStretch()
        self.source=QComboBox();self.source.addItems(['网易云音乐','LRCLIB']);self.source.setMinimumSize(138,32);sources.addWidget(self.source)
        self.source.currentIndexChanged.connect(self.changeSource)
        note(playback,'开启后将歌名和歌手发给所选歌词源。','hint');playback.addWidget(b)
        buttons=QHBoxLayout();playback.addLayout(buttons);self.versions=QPushButton('换版本');self.versions.setEnabled(False);self.versions.clicked.connect(self.chooseVersion);buttons.addWidget(self.versions)
        again=QPushButton('重试匹配');buttons.addWidget(again);again.clicked.connect(self.retry);self.optionsFound=[]
        playback.addSpacing(6);note(playback,'时间校准');self.syncBox=QVBoxLayout();playback.addLayout(self.syncBox);row(playback,'歌词提前量',self.shift);playback.addStretch()
        from PySide6.QtWidgets import QFontComboBox
        fontRow=QHBoxLayout();appearance.addLayout(fontRow);fontRow.addWidget(QLabel('字幕字体'))
        self.fontChoice=QFontComboBox();self.fontChoice.setFontFilters(QFontComboBox.ScalableFonts)
        self.fontChoice.setCurrentFont(QFont('SimSun'));self.fontChoice.setMinimumHeight(32);fontRow.addWidget(self.fontChoice,1)
        self.boldText=QCheckBox('加粗');self.boldText.setChecked(True);fontRow.addWidget(self.boldText)
        palette=QHBoxLayout();appearance.addLayout(palette);palette.addWidget(pick);palette.addWidget(reset)
        for name,field in [('字幕大小',self.zoom),('不透明度',self.alpha),('不整齐度',self.rough)]:row(appearance,name,field)
        shortLine=QHBoxLayout();appearance.addLayout(shortLine)
        self.short=QCheckBox('短句放大');self.short.setChecked(True);shortLine.addWidget(self.short);shortLine.addStretch()
        self.strength=QSpinBox();self.strength.setRange(0,200);self.strength.setSingleStep(5);self.strength.setValue(60);self.strength.setPrefix('最大 +');self.strength.setSuffix('%');self.strength.setFixedWidth(138);shortLine.addWidget(self.strength)
        self.short.toggled.connect(self.strength.setEnabled)
        self.short.setToolTip('忽略空格和标点，1 个字放大最多，13 个字及以上保持基础字号')
        note(appearance,'屏幕布局');row(appearance,'最大倾角',self.tilt);row(appearance,'框内分布范围',self.spread)
        self.regions=[];self.picking=False;self.fontFiles={}
        addFont=QPushButton('添加字体');fontRow.addWidget(addFont);addFont.clicked.connect(self.importFonts)
        line=QHBoxLayout();appearance.addLayout(line)
        self.selectArea=QPushButton('添加选区');self.undoArea=QPushButton('撤销上框');resetArea=QPushButton('恢复全屏')
        line.addWidget(self.selectArea);line.addWidget(self.undoArea);line.addWidget(resetArea);appearance.addStretch()
        self.selectArea.clicked.connect(self.pickArea)
        resetArea.clicked.connect(lambda:self.setAreas([]));self.undoArea.clicked.connect(lambda:self.setAreas(self.regions[:-1]));self.setAreas([])
        note(motion,'分句与同屏');motion.addWidget(self.split);row(motion,'同屏上限',self.count);row(motion,'上一句续留',self.tail)
        from PySide6.QtWidgets import QComboBox
        note(motion,'逐字效果');row(motion,'抖动幅度',self.shake)
        effects=QHBoxLayout();motion.addLayout(effects);effects.addWidget(self.enhance);effects.addStretch()
        self.effect=QComboBox();self.effect.addItems(['震颤收缩','逐字淡化']);self.effect.setMinimumSize(138,32);effects.addWidget(self.effect)
        self.enhance.toggled.connect(self.effect.setEnabled);self.layer.soft=False
        self.effect.currentIndexChanged.connect(lambda i:setattr(self.layer,'soft',i==1))
        row(motion,'逐字消失时长',duration);row(motion,'提前消失',gap);motion.addStretch()
        note(box,'最小化后继续运行    ·    关闭窗口退出','hint')
        self.durationField=duration;self.gapField=gap;self.applyColor=apply_color
        self.saveButton=QPushButton('保存设置');header.addWidget(self.saveButton)
        self.media.connect(self.receive);self.result.connect(self.done);self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(25)
    def receive(self,data):
        if isinstance(data,str):self.data=None;self.error=data;return
        self.data=data;self.stamp=clock()
        if data[0]!=self.key:
            self.songLength.setTime(self.songLength.minimumTime());self.barLast=None;self.sample=None;self.mode='估时'
            self.key=data[0];self.manual=False;self.rows=[];self.lookup()
        elif self.optionsFound and not self.manual and data[2]>0 and abs(data[2]-self.scoredEnd)>1:
            self.rankVersions()
    def changeSource(self,*args):
        if self.net.isChecked():self.manual=False
        self.lookup()
    def retry(self):
        if not self.key or not self.net.isChecked():
            QMessageBox.information(self,'重试匹配','请先播放歌曲并开启自动匹配歌词。');return
        self.lyricCache.pop((self.source.currentIndex(),self.key),None)
        self.manual=False;self.lookup()
    def lookup(self,*args):
        self.token+=1
        self.optionsFound=[];self.versions.setEnabled(False)
        if self.manual:return
        self.rows=[];self.note='请选择 LRC 或开启自动匹配'
        if self.net.isChecked() and self.key and self.key[0]:
            cached=self.lyricCache.get((self.source.currentIndex(),self.key))
            if cached:self.done(self.token,(cached.copy(),'cached'));return
            self.note='已识别歌曲 · 正在查找歌词…';threading.Thread(target=fetch,args=(self,self.key,self.token,self.source.currentIndex()),daemon=True).start()
    def done(self,n,result):
        if n!=self.token or self.manual:return
        self.optionsFound,self.note=result;self.versions.setEnabled(bool(self.optionsFound))
        if self.optionsFound:self.rankVersions()
        if result[1]=='preview':self.note+=' · 补充版本中';return
        if result[1]=='cached':self.note+=' · 缓存';return
        if len(self.lyricCache)>=40:self.lyricCache.pop(next(iter(self.lyricCache)))
        self.lyricCache[(self.source.currentIndex(),self.key)]=self.optionsFound.copy()
    def rankVersions(self):
        end=self.data[2] if self.data else 0;self.scoredEnd=end
        self.optionsFound.sort(key=lambda x:(not x[0],abs(x[1]-end) if x[1] and end else (6 if not x[1] else 0)))
        ok,duration,name,artist,album,rows=self.optionsFound[0]
        if not ok or (duration and end and abs(duration-end)>6):
            self.rows=rows;self.note=f'已暂选 {name} · {artist}（可换版本）';return
        self.rows=rows
        source=album.rsplit(' · ',1)[-1] if self.source.currentIndex()==0 else 'LRCLIB'
        self.note=f'{source} · 已匹配 {len(rows)} 行 · {len(self.optionsFound)} 个版本'
    def chooseVersion(self):
        from PySide6.QtWidgets import QInputDialog
        token=self.token;items=list(self.optionsFound)
        labels=[]
        for i,(_,duration,name,artist,album,rows) in enumerate(items):
            length='%02d:%02d'%divmod(duration,60) if duration else '--:--'
            labels.append(f'{i+1}. {length}  {name} — {artist}  {album}  ({len(rows)} 行)')
        selected,ok=QInputDialog.getItem(self,'换版本','选择带时间戳的歌词',labels,0,False)
        if ok and token==self.token:
            i=labels.index(selected);self.rows=items[i][-1];self.manual=True;self.note='已手选 · '+labels[i][:48]
    def load(self):
        if not self.data:QMessageBox.information(self,'提示',self.error);return
        path=QFileDialog.getOpenFileName(self,'选择歌词','','Lyrics (*.lrc)')[0]
        if not path:return
        try:
            raw=Path(path).read_bytes()
            try:rows=parse(raw.decode('utf-8-sig'))
            except UnicodeError:rows=parse(raw.decode('gb18030'))
            if not rows:raise ValueError('找不到带时间戳的歌词')
        except Exception as e:QMessageBox.warning(self,'读取失败',str(e));return
        self.token+=1;self.manual=True;self.rows=rows;self.note='本地歌词';self.demo.setChecked(False)
    demoRows=[(0,'信号中断，仍有回声'),(3,'ECHO FADES'),(6,'在裂缝里，灯光依然亮着'),(9,'下一秒，噪声归零。')]
    def visibleLines(self,rows,t,end):
        options=(self.split.isChecked(),end,self.count.value(),self.tail.value())
        if getattr(self,'sourceRows',None) is not rows or self.options!=options:
            parts=[]
            for i,(start,text) in enumerate(rows):
                stop=min(start+12,rows[i+1][0] if i+1<len(rows) else (end if end>start else start+6))
                chunks=[s.strip() for s in re.split(r'[,，]',text) if s.strip()] if options[0] else [text]
                total=sum(map(len,chunks));cursor=start
                for chunk in chunks:
                    if not chunk:continue
                    finish=cursor+(stop-start)*len(chunk)/total
                    parts.append((cursor,finish,chunk));cursor=finish
            self.timeline=[];limit=options[2]
            for j,(start,finish,chunk) in enumerate(parts):
                stop=finish+(options[3] if limit>1 else 0)
                if j+limit<len(parts):stop=min(stop,parts[j+limit][0])
                if end>start:stop=min(stop,end)
                self.timeline.append((start,stop,chunk))
            self.sourceRows=rows;self.options=options
        idx=bisect.bisect_right(self.timeline,t,key=lambda r:r[0]);frames=[]
        for j in range(max(0,idx-options[2]),idx):
            start,stop,chunk=self.timeline[j]
            if t<stop:
                speed=max(1,1/max(.01,stop-start));frames.append((chunk,j,(t-start)*speed,(stop-t)*speed))
        return frames
    def tick(self):
        frames=[];now=clock()
        if self.demo.isChecked():
            frames=self.visibleLines(self.demoRows,(now-self.demoStart)%12,12);status='演示中  /  切换到跟随模式以显示真实歌词'
        elif self.data:
            key,t,end,playing,rate=self.data;t+=(now-self.stamp)*rate if playing else 0;t+=self.shift.value()/1000
            status=' · '.join(key)+'\n'+self.note+('  /  暂停' if not playing else '')
            if end<=0:status+='  /  未报告时长，请检查进度同步'
            frames=self.visibleLines(self.rows,t,end)
        else:status=self.error
        frames,status=self.composeText(frames,status,now)
        if status!=self.label.text():self.label.setText(status)
        if not frames:
            if self.layer.isVisible():self.layer.hide()
            if self.timer.interval()!=100:self.timer.setInterval(100)
            return
        self.layer.boost=self.strength.value()/100 if self.short.isChecked() else 0
        self.layer.zoom=self.zoom.value()/100;self.layer.rough=self.rough.value()/100
        self.layer.controls=(self.tilt.value(),self.spread.value(),self.shake.value())
        if self.picking:return
        layer=self.layer;rect=self.displayRect()
        layer.frames=frames;layer.frame=frames[-1]
        phases=[];moving=False
        for text,i,age,left in frames:
            total=age+left
            dynamic=(layer.controls[2]>0 or age<min(.115*len(text),.34*total) or left<=min(.6*total,layer.duration+min(layer.gap,.5*total)))
            moving|=dynamic
            phases.append((text,i,(age,left) if dynamic else None))
        interval=25 if moving else 65
        if self.timer.interval()!=interval:self.timer.setInterval(interval)
        layer.typeface=(self.fontChoice.currentFont().family(),self.boldText.isChecked())
        signature=(rect,phases,layer.controls,layer.zoom,layer.rough,layer.boost,getattr(layer,'ink',None),layer.windowOpacity(),layer.duration,layer.gap,layer.enhanced,layer.soft,layer.typeface)
        if signature!=getattr(self,'paintKey',None) or not layer.isVisible():
            self.paintKey=signature
            if layer.geometry()!=rect:layer.setGeometry(rect)
            if not layer.isVisible():layer.show()
            layer.update()
    def closeEvent(self,event):self.timer.stop();self.layer.close();QApplication.quit()

def bar_worker(pipe):
    import BarClock as bar
    async def run():
        engine=bar.OcrEngine.try_create_from_user_profile_languages()
        while True:
            key=pipe.recv();now=clock()
            if key is None:
                from PIL import Image,ImageDraw,ImageFont
                im=Image.new('RGB',(900,100));ImageDraw.Draw(im).text((200,25),'01:23   /   03:45',font=ImageFont.truetype('arial.ttf',20),fill='white');bar.capture=lambda _:im
            try:result=await bar.read(engine,key)
            except Exception:result=None
            active=None
            if key and not result:
                try:
                    from pycaw.pycaw import AudioUtilities
                    states=[s.State for s in AudioUtilities.GetAllSessions() if s.Process and s.Process.name().lower()=='cloudmusic.exe']
                    if states:active=1 in states
                except Exception:pass
            pipe.send((key,now,result,active))
    try:asyncio.run(run())
    except (EOFError,BrokenPipeError):pass

class LivePanel(Panel):
    titleSignal=Signal(object)
    def __init__(self):
        super().__init__()
        from PySide6.QtWidgets import QTimeEdit,QHBoxLayout
        self.demo.setChecked(False);self.error='等待网易云窗口显示歌曲名';self.nativeUntil=0
        self.setWindowTitle('失序频段  /  07 · 逐字退场')
        self.titleSignal.connect(self.windowSong)
        bar=QHBoxLayout();self.syncBox.addLayout(bar)
        self.syncTime=QTimeEdit();self.syncTime.setDisplayFormat('mm:ss');bar.addWidget(self.syncTime)
        self.adjust=QPushButton('按此时间校准');self.adjust.clicked.connect(self.align);bar.addWidget(self.adjust)
        self.hold=QPushButton('暂停计时');self.hold.clicked.connect(self.toggle);bar.addWidget(self.hold)
        self.indicator=QLabel();self.indicator.setWordWrap(True);self.indicator.setObjectName('hint');self.syncBox.insertWidget(0,self.indicator)
        self.lyricCache={}
        self.setWindowTitle('失序频段  /  22 · 详情页对时')
        from PySide6.QtWidgets import QPlainTextEdit,QComboBox,QDoubleSpinBox
        self.player=QComboBox();self.player.addItems(['自动识别音乐播放器','仅 QQ 音乐','仅网易云音乐','通用 · 系统当前媒体（含浏览器）'])
        self.player.setMinimumHeight(32);self.tabs.widget(0).layout().insertWidget(0,self.player)
        self.playerMode=0;self.originName='';self.isNcm=False;self.sessionUntil=0
        self.error='等待音乐播放器提供曲目信息';self.player.currentIndexChanged.connect(self.changePlayer)
        self.tabs.tabBar().setStyleSheet('QTabBar::tab{padding:10px 15px}')
        tab=QWidget();self.tabs.addTab(tab,'自定义文本');layout=QVBoxLayout(tab)
        layout.setContentsMargins(16,16,16,16);layout.setSpacing(10)
        self.textMode=QComboBox();self.textMode.addItems(['独立播放 · 只显示自定义文本','叠加播放 · 保留歌曲歌词']);self.textMode.setMinimumHeight(32);layout.addWidget(self.textMode)
        self.editor=QPlainTextEdit();self.editor.setPlaceholderText('在这里输入或粘贴文字，每行一句。\n空行会跳过，句内逗号保留。');self.editor.setStyleSheet('background:#24242e;border:1px solid #444451;padding:8px');layout.addWidget(self.editor,1)
        settings=QHBoxLayout();layout.addLayout(settings);self.lineTime=QDoubleSpinBox();self.lineTime.setRange(1,120);self.lineTime.setDecimals(1);self.lineTime.setSingleStep(.5);self.lineTime.setValue(5);self.lineTime.setPrefix('每句 ');self.lineTime.setSuffix(' 秒');settings.addWidget(self.lineTime)
        self.repeatText=QCheckBox('循环播放');self.repeatText.setChecked(True);settings.addWidget(self.repeatText)
        self.textInfo=QLabel('编辑后点击开始。自定义文本不会发给歌词源。');self.textInfo.setWordWrap(True);layout.addWidget(self.textInfo)
        controls=QHBoxLayout();layout.addLayout(controls);self.script=[];self.frozen=None
        start=QPushButton('开始 / 重播');self.pauseText=QPushButton('暂停');self.endText=QPushButton('停止')
        for button in (start,self.pauseText,self.endText):controls.addWidget(button)
        start.clicked.connect(self.startText);self.pauseText.clicked.connect(self.toggleText);self.endText.clicked.connect(self.stopText)
        self.pauseText.setEnabled(False);self.endText.setEnabled(False)
        self.demo.toggled.connect(lambda on:self.stopText() if on and self.script else None)
        durationRow=QHBoxLayout();self.syncBox.addLayout(durationRow);durationRow.addWidget(QLabel('歌曲总时长（00:00 自动）'))
        self.songLength=QTimeEdit();self.songLength.setDisplayFormat('mm:ss');durationRow.addWidget(self.songLength)
        self.songLength.timeChanged.connect(lambda _:setattr(self,'barLast',None))
        self.zoom.setValue(80);self.alpha.setValue(60);self.rough.setValue(60)
        self.tilt.setValue(30);self.spread.setValue(90)
        self.count.setValue(3);self.tail.setValue(4.0);self.shake.setValue(0)
        self.auto=QCheckBox('自动对时 · 本机识别网易云播放栏');self.syncBox.insertWidget(0,self.auto)
        self.auto.setChecked(True);self.reader=None;self.sample=None;self.mode='估时';self.pending=False
        self.scan=QTimer(self);self.scan.timeout.connect(self.pollBar);self.scan.start(550)
        self.auto.toggled.connect(self.resetClock);self.adjust.clicked.connect(lambda:self.auto.setChecked(False));self.hold.clicked.connect(lambda:self.auto.setChecked(False))
        self.intervalText=QDoubleSpinBox();self.intervalText.setRange(.2,120);self.intervalText.setDecimals(1)
        self.intervalText.setSingleStep(.1);self.intervalText.setValue(2);self.intervalText.setPrefix('出句间隔 ')
        self.intervalText.setSuffix(' 秒');settings.insertWidget(1,self.intervalText)
        self.textInfo.setText('间隔越短，同屏句子越多。调整后点「开始 / 重播」。')
        from PySide6.QtCore import QSettings,QStandardPaths
        self.config=QSettings(str(Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)).parent/'FaultLyrics'/'settings.ini'),QSettings.IniFormat)
        self.saveButton.setToolTip('保存各页设置和编辑框文字到本机：'+self.config.fileName())
        self.saveButton.clicked.connect(self.savePrefs)
        if '--test' in sys.argv:self.restorePrefs()
    def startText(self):
        lines=[s.strip() for s in self.editor.toPlainText().splitlines() if s.strip()]
        if not lines:
            self.textInfo.setText('请先输入至少一行文字。');return
        self.demo.setChecked(False);self.script=lines;self.frozen=None
        self.textStarted=clock();self.seconds=self.lineTime.value();self.spacing=self.intervalText.value();self.slotsByLine={}
        self.pauseText.setText('暂停');self.pauseText.setEnabled(True);self.endText.setEnabled(True)
        self.tick()
    def toggleText(self):
        if not self.script:return
        if self.frozen is None:
            self.frozen=clock();self.pauseText.setText('继续')
        else:
            self.textStarted+=clock()-self.frozen;self.frozen=None;self.pauseText.setText('暂停')
    def stopText(self):
        self.script=[];self.frozen=None;self.pauseText.setText('暂停');self.pauseText.setEnabled(False);self.endText.setEnabled(False)
        self.textInfo.setText('已停止 · 编辑后点击开始。')
    def composeText(self,frames,status,now):
        if not self.script:return frames,status
        elapsed=max(0,(self.frozen if self.frozen is not None else now)-self.textStarted)
        n=len(self.script);repeat=self.repeatText.isChecked();limit=self.count.value()
        if not repeat and elapsed>=(n-1)*self.spacing+self.seconds:
            self.stopText();self.textInfo.setText('播放完毕');return frames,status
        serial=int((elapsed+1e-9)/self.spacing)
        if not repeat:serial=min(serial,n-1)
        overlay=self.textMode.currentIndex()==1
        if not overlay:frames=[]
        visible=[]
        for j in range(max(0,serial-limit+1),serial+1):
            age=max(0,elapsed-j*self.spacing)
            life=min(self.seconds,limit*self.spacing) if not repeat and j+limit<n else self.seconds
            if age<life:visible.append((j,age,life-age))
        self.slotsByLine={j:self.slotsByLine[j] for j,_,_ in visible if j in self.slotsByLine}
        occupied={i%8 for _,i,_,_ in frames};occupied.update(s for s in self.slotsByLine.values())
        custom=[]
        for j,age,left in visible:
            if j not in self.slotsByLine:
                slot=10000+j*9
                slot=next((s for s in range(slot,slot+8) if s%8 not in occupied),slot)
                self.slotsByLine[j]=slot;occupied.add(slot%8)
            custom.append((self.script[j%n],self.slotsByLine[j],age,left))
        info=('已暂停' if self.frozen is not None else '播放中')+f' · 第 {serial%n+1}/{n} 行 · 每隔 {self.spacing:g} 秒 · 同屏 {len(custom)} 句'
        if self.textInfo.text()!=info:self.textInfo.setText(info)
        return frames+custom,status if overlay and self.data else '自定义文本  /  '+info
    def resetClock(self,*args):
        self.sample=self.barLast=self.lastClock=None;self.relock=True;self.mode='估时';self.pending=False
        if self.reader:
            self.pipe.close();self.reader.terminate();self.reader=None
    def closeEvent(self,event):
        self.scan.stop();self.resetClock();super().closeEvent(event)
    def prefs(self):
        return [('zoom alpha rough tilt spread shake shift count tail durationField gapField strength lineTime intervalText','value','setValue'),
                ('split enhance short repeatText auto net','isChecked','setChecked'),
                ('player source effect textMode','currentIndex','setCurrentIndex'),
                ('editor','toPlainText','setPlainText')]
    def loadFontFile(self,path):
        from PySide6.QtGui import QFontDatabase
        if path in self.fontFiles:return self.fontFiles[path]
        if not isinstance(path,str) or Path(path).suffix.lower() not in ('.ttf','.otf','.ttc','.otc') or not Path(path).is_file():return []
        families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(path))
        if families:self.fontFiles[path]=families
        return families
    def importFonts(self):
        paths,_=QFileDialog.getOpenFileNames(self,'添加本地字体','','字体文件 (*.ttf *.otf *.ttc *.otc)')
        missing=[]
        for path in paths:
            families=self.loadFontFile(path)
            if families:self.fontChoice.setCurrentFont(QFont(families[0]))
            else:missing.append(Path(path).name)
        if missing:QMessageBox.warning(self,'字体无法载入','、'.join(missing))
    def displayRect(self):
        screens=[s.geometry() for s in QApplication.screens()]
        valid=[r for r in self.regions if any(s.contains(r) for s in screens)] or [self.screen().availableGeometry()]
        outer=QRect(valid[0])
        for r in valid[1:]:outer=outer.united(r)
        self.layer.zones=[r.translated(-outer.x(),-outer.y()) for r in valid]
        return outer
    def pickArea(self):
        picker=AreaPicker(self.screen());self.picking=True;self.layer.hide();self.hide()
        picker.existing=[r.translated(-picker.x(),-picker.y()) for r in self.regions]
        try:
            if picker.exec()==QDialog.Accepted:
                area=picker.selection.translated(picker.geometry().topLeft())
                if area not in self.regions:self.setAreas(self.regions+[area])
        finally:
            self.picking=False;self.show();self.activateWindow();self.tick()
    def savePrefs(self):
        values={name:getattr(getattr(self,name),getter)() for names,getter,_ in self.prefs() for name in names.split()}
        ink=getattr(self.layer,'ink',None)
        values['color']=ink.name() if ink else ''
        values['areas']=[r.getRect() for r in self.regions]
        values['fontFiles']=list(self.fontFiles)
        values['fontFamily']=self.fontChoice.currentFont().family()
        values['fontBold']=self.boldText.isChecked()
        self.config.setValue('preferences',json.dumps(values,ensure_ascii=False));self.config.sync()
        if self.config.status().value:
            QMessageBox.warning(self,'保存失败','请检查配置目录是否可写：'+self.config.fileName());return
        self.saveButton.setText('已保存')
        QTimer.singleShot(1600,lambda:self.saveButton.setText('保存设置'))
    def restorePrefs(self):
        try:
            values=json.loads(self.config.value('preferences','{}'))
            if not isinstance(values,dict):return
            for names,getter,setter in self.prefs():
                for name in names.split():
                    field=getattr(self,name);v=values.get(name)
                    if type(v) is not type(getattr(field,getter)()):continue
                    if setter=='setCurrentIndex':
                        if not 0<=v<field.count():continue
                    getattr(field,setter)(v)
            for file in values.get('fontFiles',[]):self.loadFontFile(file)
            family=values.get('fontFamily')
            if isinstance(family,str) and self.fontChoice.findText(family)>=0:self.fontChoice.setCurrentFont(QFont(family))
            if isinstance(values.get('fontBold'),bool):self.boldText.setChecked(values['fontBold'])
            areas=values.get('areas',[values.get('area')])
            self.setAreas([QRect(*r) for r in areas if isinstance(r,list) and len(r)==4 and all(type(x)==int for x in r) and r[2]>=100 and r[3]>=60])
            ink=QColor(values.get('color',''))
            if ink.isValid():self.applyColor(ink)
        except (ValueError,TypeError,OverflowError):self.textInfo.setText('设置文件异常，请重新保存。')
    def pollBar(self):
        if not self.isNcm or not self.auto.isChecked() or not self.data or self.demo.isChecked() or clock()<self.nativeUntil:return
        import multiprocessing as mp
        try:
            if not self.reader:
                self.pipe,child=mp.Pipe();self.reader=mp.Process(target=bar_worker,args=(child,),daemon=True);self.reader.start();child.close()
            if not self.reader.is_alive():raise RuntimeError()
            if self.pending:
                if not self.pipe.poll():
                    if clock()-self.sent>8:raise TimeoutError()
                    return
                key,now,result,active=self.pipe.recv();self.pending=False
                if key==self.key and clock()-now<2:self.observe(key,now,result,active)
            self.pipe.send(self.key);self.sent=clock();self.pending=True
        except Exception:
            self.auto.setChecked(False);self.mode='识别不可用 · 估时'
    def observe(self,key,now,result,active=None):
        if result and result[0]=='bar':
            value=self.songLength.time()
            duration=value.minute()*60+value.second()
            if not duration and self.optionsFound:
                duration=next((item[1] for item in self.optionsFound if item[-1] is self.rows),0)
            if not duration:
                self.mode='进度 %.1f%% · 缺少曲目时长，估时'%(result[1]*100);return
            pos=duration*result[1];last=getattr(self,'barLast',None)
            self.barLast=(key,now,pos,duration);self.sample=None;self.relock=True
            if not last or key!=last[0] or last[3]!=duration or not 0<now-last[1]<2 or not -.15<=pos-last[2]<(now-last[1])*2+.5:
                self.barMotion=now;self.mode='核对进度条';return
            if pos>last[2]+.02:self.barMotion=now
            playing=now-self.barMotion<1.25
            if playing and self.data and self.data[0]==key and self.data[3] and self.data[2]==duration:
                predicted=self.data[1]+max(0,now-self.stamp)*self.data[4]
                if abs(predicted-pos)<1.15:
                    pos=min(duration,predicted if pos==last[2] else .65*predicted+.35*pos)
            super().receive((key,pos,duration,playing,1));self.stamp=now
            self.mode='进度条估算' if playing else '进度条暂停';return
        self.barLast=None
        if not result:
            self.sample=None;self.lastClock=None;self.relock=True
            self.mode='后台估时' if active else ('音频暂停 · 估时' if active is False else '未读到时间 · 估时')
            if active is not None and self.data and self.key==key:
                k,t,end,on,r=self.data
                if on!=active:
                    t+=max(0,now-self.stamp)*r if on else 0
                    super().receive((key,t,end,active,r));self.stamp=now
            return
        pos,end=result;prev=self.sample;self.sample=(key,now,pos,end);self.mode='核对中'
        if not prev or prev[0]!=key or prev[3]!=end or not 0<now-prev[1]<2.5 or not 0<=pos-prev[2]<=now-prev[1]+1:return
        if pos!=prev[2]:self.changed=now;playing=True
        else:
            if getattr(self,'lastClock',None)!=(key,pos,end):self.changed=prev[1]
            playing=now-self.changed<1.35
        self.lastClock=(key,pos,end)
        predicted=self.data[1]+(now-self.stamp if self.data[3] else 0)
        target=pos+.35 if playing else pos
        relock=getattr(self,'relock',True) or not self.data[3]
        if playing and pos==prev[2] and not relock and abs(predicted-target)<.65:target=predicted
        elif playing and pos==prev[2]+1 and now-prev[1]<1:
            edge=pos+(now-prev[1])/2
            target=edge if relock or abs(predicted-edge)>.55 else .75*predicted+.25*edge
        self.relock=False
        super().receive((key,target,end,playing,1));self.stamp=now;self.mode='播放栏对时' if playing else '播放栏暂停'
    def receive(self,data):
        if isinstance(data,str):return
        if len(data)==3:
            mode,app,data=data
            if mode!=self.playerMode:return
            kind=identify(app);name={1:'QQ 音乐',2:'网易云音乐'}.get(kind,app[:32])
            if kind==2 and not data[2] and self.auto.isChecked():return
            if self.reader:self.resetClock()
            self.originName=name;self.isNcm=False;self.sessionUntil=clock()+2
            if data[2]<=0:
                self.nativeUntil=0;self.mode='系统估时'
                key,_,_,playing,rate=data
                if self.key==key and self.data:
                    t=self.data[1]+(clock()-self.stamp)*self.data[4] if self.data[3] else 0
                    if self.data[3]==playing and self.data[4]==rate:return
                else:t=0
                super().receive((key,t,0,playing,rate));self.mode='系统估时';return
        self.nativeUntil=clock()+2;super().receive(data)
    def windowSong(self,key):
        if clock()<max(self.nativeUntil,self.sessionUntil):return
        if key and len(key)==3:
            mode,qq,net=key
            if mode!=self.playerMode:return
            key=qq or net
            self.originName='QQ 音乐' if qq else '网易云音乐' if net else ''
            self.isNcm=bool(net and not qq)
            if not self.isNcm and self.reader:self.resetClock()
        if not key:
            self.data=None;return
        if not self.data or self.key!=key:
            self.syncTime.setTime(self.syncTime.minimumTime());super().receive((key,0,0,True,1))
    def align(self):
        if self.data and clock()>=self.nativeUntil:
            t=self.syncTime.time();super().receive((self.key,t.minute()*60+t.second(),0,True,1));self.demo.setChecked(False)
    def toggle(self):
        if self.data and clock()>=self.nativeUntil:
            k,t,end,on,r=self.data;super().receive((k,t+(clock()-self.stamp if on else 0),0,not on,1))
    def tick(self):
        super().tick();active=bool(self.data) and clock()>=self.nativeUntil
        for b in (self.syncTime,self.adjust,self.hold):b.setEnabled(active)
        if active:
            k,t,end,on,r=self.data;t=int(t+(clock()-self.stamp if on else 0));self.hold.setText('暂停计时' if on else '继续计时')
            self.indicator.setText(self.originName+' · '+self.mode+'  %02d:%02d'%divmod(t,60))
        elif self.data:
            _,pos,end,on,r=self.data;pos=int(min(end,pos+((clock()-self.stamp)*r if on else 0)))
            self.indicator.setText(self.originName+' · 系统进度同步  %02d:%02d'%divmod(pos,60))
        else:self.indicator.setText('等待播放器提供曲目 · 可在上方切换播放器')
        self.auto.setVisible(self.playerMode in (0,2))
    def setAreas(self,areas):
        self.regions=areas;self.undoArea.setEnabled(bool(areas));self.selectArea.setText(f'添加选区（{len(areas)}）')
    def changePlayer(self,index):
        self.playerMode=index;self.nativeUntil=self.sessionUntil=0
        self.token+=1;self.data=self.key=None;self.rows=[];self.optionsFound=[]
        self.versions.setEnabled(False);self.originName='';self.isNcm=False;self.resetClock()
        self.error=['等待音乐播放器提供曲目信息','等待 QQ 音乐提供曲目或窗口标题','等待网易云音乐播放','等待 Windows 当前媒体会话'][index]

if __name__=='__main__':
    import multiprocessing as mp
    mp.freeze_support()
    app=QApplication(sys.argv);ui=LivePanel();ui.show()
    if '--test' not in sys.argv:threading.Thread(target=title_watch,args=(ui,),daemon=True).start()
    if '--test' in sys.argv:
        parent,child=mp.Pipe();worker=mp.Process(target=bar_worker,args=(child,),daemon=True);worker.start();child.close();parent.send(None)
        assert parent.poll(15) and parent.recv()[2]==(83,225)
        parent.close();worker.join(2)
        key=('测试','');ui.windowSong(key);base=clock()
        for j,pos in enumerate([82,83,83,83,83]):ui.observe(key,base+j*.55,(pos,225))
        assert not ui.data[3]
        ui.observe(key,base+3,(84,225));assert ui.data[3]
        ui.observe(key,base+4,(142,225));ui.observe(key,base+5,(143,225));assert int(ui.data[1])==143
        assert parse('[00:01.25][00:02]A')==[(1.25,'A'),(2.0,'A')]
        ui.tick();ui.layer.grab();ui.receive((('测试',''),1.5,10,True,1));ui.rows=parse('[00:01]测试');ui.demo.setChecked(False);ui.tick();assert ui.layer.frame[0]=='测试';QTimer.singleShot(300,ui.close)
    else:threading.Thread(target=lambda:asyncio.run(watch(ui)),daemon=True).start()
    sys.exit(app.exec())
