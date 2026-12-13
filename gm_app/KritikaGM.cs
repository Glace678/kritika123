using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Json = System.Collections.Generic.Dictionary<string,object>;

namespace Kritika
{
    // No embedded web view, external libraries, or stored credentials.
    internal sealed class GMApp : Form
    {
        static readonly Color Night=Color.FromArgb(16,21,24), Slate=Color.FromArgb(24,34,38);
        static readonly Color Mint=Color.FromArgb(172,246,165);
        static readonly string[] Keys={"live","players","characters","fairplay","tuning","world","backups","audit","patches"};
        static readonly string[] Titles={"运行总览","在线会话","角色档案","公平性记录","参数参考","活跃场景","备份校验","访问审计","补丁清单"};
        readonly string bookmarks=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "KritikaViewer","servers.txt");
        readonly ComboBox server=new ComboBox();
        readonly TextBox user=new TextBox(), password=new TextBox(), search=new TextBox();
        readonly Button login=new Button(), refresh=new Button(), lab=new Button();
        readonly Button[] tabs=new Button[9];
        readonly DataGridView grid=new DataGridView();
        readonly Label info=new Label(), title=new Label();
        readonly Plot live=new Plot();
        int selected,generation,revision;
        Connection active;
        volatile bool quitting;

        internal sealed class Connection
        {
            public readonly Uri Root;
            public readonly CookieContainer Cookies=new CookieContainer();
            public volatile HttpWebRequest Stream;
            public volatile bool Stopped;
            public string Role,Csrf;public bool Practice;
            public Connection(Uri root) { Root=root; }
            public HttpWebRequest Request(string suffix)
            {
                var r=(HttpWebRequest)WebRequest.Create(new Uri(Root,"api/"+suffix));
                r.Proxy=null; r.AllowAutoRedirect=false; r.Timeout=r.ReadWriteTimeout=6500;
                r.CookieContainer=Cookies; r.ServicePoint.ConnectionLimit=6;
                return r;
            }
            public Json Call(string path,string form)
            {
                var r=Request(path);
                if(form!=null) {
                    r.Method="POST"; r.ContentType="application/x-www-form-urlencoded";
                    if(Csrf!=null) r.Headers.Add("X-P9-CSRF",Csrf);
                    var payload=Encoding.UTF8.GetBytes(form);
                    r.ContentLength=payload.Length;
                    using (Stream s=r.GetRequestStream()) s.Write(payload,0,payload.Length);
                }
                using (var reply=r.GetResponse())
                using (var sr=new StreamReader(reply.GetResponseStream(),Encoding.UTF8))
                    return Decode(sr.ReadToEnd());
            }
        }
        static Json Decode(string json) { return new JavaScriptSerializer().Deserialize<Json>(json); }
        static string Url(string s) { return Uri.EscapeDataString(s); }
        static Uri Local(string input)
        {
            Uri u;
            if(!Uri.TryCreate(input.Trim(),UriKind.Absolute,out u) || u.Scheme!="http" ||
                (u.Host!="127.0.0.1" && u.Host!="localhost") || u.Port<1024 ||
                u.UserInfo!="" || u.PathAndQuery!="/" || u.Fragment!="")
                throw new FormatException("仅接受 http://127.0.0.1:端口/ 或 localhost");
            return u;
        }
        static void Style(Button b,string text)
        {
            b.Text=text;b.Width=108;b.Height=35;b.BackColor=Slate;b.ForeColor=Color.White;
            b.FlatStyle=FlatStyle.Flat;b.FlatAppearance.BorderColor=Color.FromArgb(54,72,76);
            b.Cursor=Cursors.Hand;
        }
        static void StyleInput(Control c,int width,string text)
        {
            c.Text=text;c.Width=width;c.BackColor=Night;c.ForeColor=Color.White;
            c.Margin=new Padding(4,7,4,0);
        }
        public GMApp()
        {
            Text="Kritika  /  运行中心";AutoScaleMode=AutoScaleMode.Dpi;
            StartPosition=FormStartPosition.CenterScreen;Size=new Size(1240,760);MinimumSize=new Size(850,575);
            Font=new Font("Microsoft YaHei UI",10);BackColor=Night;ForeColor=Color.White;
            Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            var top=new FlowLayoutPanel { Dock=DockStyle.Top,AutoSize=true,Padding=new Padding(14),BackColor=Slate };
            var save=new Button();Style(save,"收藏地址"); Style(login,"连接");
            StyleInput(server,232,"http://127.0.0.1:28080/");StyleInput(user,108,"admin");StyleInput(password,185,"");
            password.UseSystemPasswordChar=true;
            server.AccessibleName="本机服务器地址";user.AccessibleName="账号";password.AccessibleName="一次性口令";
            top.Controls.AddRange(new Control[]{server,save,user,password,login});
            LoadBookmarks();save.Click+=delegate{SaveBookmark();};login.Click+=delegate{Link();};
            var nav=new FlowLayoutPanel { Dock=DockStyle.Left,Width=180,Padding=new Padding(10),
                FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true };
            for(int i=0;i<tabs.Length;i++){
                int j=i;var b=tabs[i]=new Button();Style(b,"  0"+(j+1)+"   "+Titles[i]);b.Width=142;
                b.Height=45;b.Enabled=false;b.TextAlign=ContentAlignment.MiddleLeft;
                b.Click+=delegate{SelectTab(j);};nav.Controls.Add(b);
            }
            var surface=new Panel { Dock=DockStyle.Fill,Padding=new Padding(18) };
            var bar=new FlowLayoutPanel{Dock=DockStyle.Top,AutoSize=true,Padding=new Padding(0,0,0,12)};
            title.Font=new Font(Font.FontFamily,16,FontStyle.Bold);title.AutoSize=true;title.ForeColor=Mint;
            title.Margin=new Padding(0,4,24,0);title.Text="本机只读监控";
            StyleInput(search,225,"");search.AccessibleName="角色名或 ID";search.Visible=false;
            Style(refresh,"刷新");refresh.Enabled=false;refresh.Click+=delegate{ReadView(null);};
            Style(lab,"隔离演练");lab.Visible=false;lab.Click+=delegate{Rehearse(null);};
            bar.Controls.AddRange(new Control[]{title,search,refresh,lab});
            live.Dock=DockStyle.Top;live.Height=176;
            SetupGrid();
            surface.Controls.Add(grid);surface.Controls.Add(live);surface.Controls.Add(bar);
            info.Dock=DockStyle.Bottom;info.Height=42;info.Padding=new Padding(18,8,0,0);
            info.Text="输入本次启动生成的凭据。仅收藏本机地址，不保存口令。";
            Controls.Add(surface);Controls.Add(nav);Controls.Add(info);Controls.Add(top);
            FormClosing+=delegate{quitting=true;Disconnect();};AcceptButton=login;
        }
        void SetupGrid()
        {
            grid.Dock=DockStyle.Fill;grid.AllowUserToAddRows=false;grid.AllowUserToDeleteRows=false;
            grid.ReadOnly=true;grid.RowHeadersVisible=false;grid.BorderStyle=BorderStyle.None;
            grid.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.DisplayedCells;
            grid.BackgroundColor=Night;grid.DefaultCellStyle.BackColor=Slate;grid.GridColor=Night;
            grid.DefaultCellStyle.ForeColor=Color.WhiteSmoke;grid.DefaultCellStyle.SelectionBackColor=Color.Teal;
            grid.EnableHeadersVisualStyles=false;grid.RowTemplate.Height=36;
            grid.ColumnHeadersDefaultCellStyle.BackColor=Color.FromArgb(37,51,56);
            grid.ColumnHeadersDefaultCellStyle.ForeColor=Mint;
            grid.CellDoubleClick+=(s,e)=>{
                if(e.RowIndex>=0 && selected==6 && grid.Columns.Contains("manifest") && active!=null && active.Role=="SUPER_ADMIN")
                    ReadView(Convert.ToString(grid.Rows[e.RowIndex].Cells["manifest"].Value));
                if(e.RowIndex>=0 && (selected==1||selected==2) && grid.Columns.Contains("id") &&
                        !grid.Columns.Contains("slot_index"))
                    ReadView(Convert.ToString(grid.Rows[e.RowIndex].Cells["id"].Value));
            };
        }
        void LoadBookmarks()
        {
            try{
                if(File.Exists(bookmarks))foreach(var s in File.ReadAllLines(bookmarks))
                    if(server.Items.Count<32)server.Items.Add(Local(s).AbsoluteUri);
            }catch(Exception){info.Text="地址收藏加载失败，仍可直接输入本机地址。";}
        }
        void SaveBookmark()
        {
            try{
                string addr=Local(server.Text).AbsoluteUri;
                if(!server.Items.Contains(addr)&&server.Items.Count<32)server.Items.Add(addr);
                var list=new List<string>();foreach(string s in server.Items)list.Add(s);
                Directory.CreateDirectory(Path.GetDirectoryName(bookmarks));
                File.WriteAllLines(bookmarks,list);info.Text="已保存本机地址";
            }catch(Exception){info.Text="无法收藏：请检查本机地址和文件权限。";}
        }
        void Post(int id, Action f)
        {
            if(quitting||IsDisposed)return;
            try{BeginInvoke((Action)delegate{if(!quitting&&generation==id)f();});}
            catch(InvalidOperationException){}
        }
        static string Error(Exception ex)
        {
            var web=ex as WebException;
            if(web==null||web.Response==null)return "连接失败。请核对本机地址和服务状态。";
            using(var r=(HttpWebResponse)web.Response){
                if((int)r.StatusCode==403)return "当前身份无权读取此视图。";
                if((int)r.StatusCode==401)return "凭据无效或会话已过期。";
                if((int)r.StatusCode==429)return "请稍后重试。";
                return "HTTP "+(int)r.StatusCode;
            }
        }
        void Link()
        {
            if(active!=null){Disconnect();return;}
            Connection c;
            try{c=new Connection(Local(server.Text));}catch(FormatException e){info.Text=e.Message;return;}
            int id=++generation;login.Enabled=false;
            string form="user="+Url(user.Text)+"&password="+Url(password.Text);password.Clear();
            ThreadPool.QueueUserWorkItem(delegate{
                try{
                    var result=c.Call("login",form);c.Role=(string)result["role"];c.Csrf=(string)result["csrf"];
                    c.Practice=c.Role=="SUPER_ADMIN" && (string)result["mode"]=="isolated-fixture";
                    Post(id,delegate{
                        active=c;lab.Visible=c.Practice;lab.Enabled=true;login.Enabled=refresh.Enabled=true;login.Text="退出";AcceptButton=refresh;
                        user.Enabled=server.Enabled=password.Enabled=false;
                        for(int j=0;j<9;j++)tabs[j].Enabled=c.Role!="VIEWER"||j==0||j==4||j==5||j==8;
                        SelectTab(0);ThreadPool.QueueUserWorkItem(delegate{Listen(c,id);});
                    });
                }catch(Exception ex){string msg=Error(ex);Post(id,delegate{login.Enabled=true;info.Text=msg;});}
            });
        }
        void Disconnect()
        {
            ++generation;var c=active;active=null;
            if(c!=null){
                c.Stopped=true;var r=c.Stream;if(r!=null)r.Abort();
                ThreadPool.QueueUserWorkItem(delegate{try{c.Call("logout","");}catch(WebException ex){Error(ex);}catch(Exception){}});
            }
            login.Enabled=user.Enabled=password.Enabled=server.Enabled=true;login.Text="连接";AcceptButton=login;
            foreach(var b in tabs)b.Enabled=false;
            lab.Visible=false;info.Text="已断开";refresh.Enabled=false;grid.Columns.Clear();live.Clear();
        }
        void SelectTab(int i)
        {
            selected=i;title.Text=Titles[i];search.Visible=i==2;live.Visible=i==0;
            for(int j=0;j<tabs.Length;j++)tabs[j].ForeColor=j==i?Mint:Color.WhiteSmoke;
            ReadView(null);
        }
        void ReadView(string inventory)
        {
            int id=generation,revisionAtRequest=++revision;var c=active;if(c==null)return;
            string view=inventory==null?Keys[selected]:
                (selected==6?"inspect&manifest=":"inventory&id=")+Url(inventory);
            if(selected==2 && inventory==null)view+="&q="+Url(search.Text);
            grid.Columns.Clear();info.Text="读取中…";
            ThreadPool.QueueUserWorkItem(delegate{
                try{
                    var result=c.Call("view?view="+view,null);
                    Post(id,delegate{if(revisionAtRequest==revision)Render((IEnumerable)result["rows"]);});
                }catch(Exception ex){string msg=Error(ex);Post(id,delegate{info.Text=msg;});}
            });
        }
        void Render(IEnumerable rows)
        {
            grid.Columns.Clear();
            foreach(Json row in rows){
                foreach(string k in row.Keys)if(!grid.Columns.Contains(k))grid.Columns.Add(k,k);
                int i=grid.Rows.Add();foreach(var x in row)grid.Rows[i].Cells[x.Key].Value=x.Value;
            }
            info.Text=active.Role+(active.Practice?" · 临时演练 · ":" · 只读 · ")+grid.Rows.Count+" 条记录 · "+DateTime.Now.ToLongTimeString()+
                (selected==1||selected==2?" · 双击角色查看背包":
                 selected==6 && active.Role=="SUPER_ADMIN" && grid.Columns.Contains("manifest")?" · 双击清单逐块复核":"");
        }
        void Rehearse(string command)
        {
            int id=generation;var c=active;
            if(c==null || !c.Practice || !lab.Enabled)return;
            lab.Enabled=false;
            ThreadPool.QueueUserWorkItem(delegate{
                try{
                    Json d=c.Call("lab",command);
                    Post(id,delegate{
                        lab.Enabled=true;
                        if(command!=null) {
                            ReadView(null);
                            info.Text="演练已提交 · 版本 "+d["revision"]+" · 操作链 "+d["chain"];return;
                        }
                        string form=Worksheet(d);
                        if(form!=null && c==active)Rehearse(form);
                    });
                }catch(Exception ex){
                    string msg=Error(ex);Post(id,delegate{lab.Enabled=true;info.Text=msg+" 请重新核对版本。";});
                }
            });
        }
        string Worksheet(Json data)
        {
            var labels=new string[]{"角色数值","发放邮件","撤回邮件","禁言 / 解除","保存快照","恢复快照"};
            var ops=new string[]{"edit","mail","recall","mute","save","restore"};
            var people=new List<Json>();foreach(Json person in (IEnumerable)data["players"])people.Add(person);
            using(var f=new Form()){
                f.Text="隔离演练 · 只含临时测试数据 · 版本 "+data["revision"];
                f.Size=new Size(660,405);f.BackColor=Night;f.ForeColor=Mint;f.Font=Font;
                f.StartPosition=FormStartPosition.CenterParent;
                var bar=new FlowLayoutPanel{Dock=DockStyle.Fill,Padding=new Padding(16)};
                var mode=new ComboBox{Width=210,DropDownStyle=ComboBoxStyle.DropDownList};
                var owner=new ComboBox{Width=232,DropDownStyle=ComboBoxStyle.DropDownList};
                foreach(var p in people)owner.Items.Add(p["name"]);owner.SelectedIndex=0;
                mode.Items.AddRange(labels);mode.SelectedIndex=0;
                var fields=new FlowLayoutPanel{Width=570,Height=200,AutoScroll=true};
                var ok=new Button{DialogResult=DialogResult.OK};Style(ok,"确认演练");
                var values=new Dictionary<string,Control>();var options=new List<string>();
                Action bind=delegate{
                    fields.Controls.Clear();values.Clear();options.Clear();
                    int k=mode.SelectedIndex;owner.Enabled=k<4;var p=people[owner.SelectedIndex];
                    Action<string,string,object> box=(key,label,x)=>{
                        var v=new TextBox();StyleInput(v,136,Convert.ToString(x));
                        fields.Controls.Add(new Label{Text=label,Width=108,Margin=new Padding(4,9,0,0)});
                        values.Add(key,v);fields.Controls.Add(v);
                    };
                    ok.Enabled=true;
                    if(k==0){
                        box("level","等级",p["level"]);box("gold","金币",p["gold"]);box("points","点券",p["cash_point"]);
                        box("vip","VIP",p["vip_step"]);box("fatigue","疲劳",p["fatigue"]);
                    }else if(k==1){box("item","物品 ID","Potion");box("qty","数量 1–99",1);}
                    else if(k==3)box("seconds","秒，0 解禁",90);
                    else if(k==4)fields.Controls.Add(new Label{Width=475,Height=90,Text="保存样例角色、点券、禁言状态与邮件。审计链不可回退。"});
                    else {
                        var list=new ComboBox{Width=488,DropDownStyle=ComboBoxStyle.DropDownList};
                        if(k==2){
                            foreach(Json m in (IEnumerable)data["mail"]){
                                if(!m["owner"].Equals(p["id"])||!m["claimed"].Equals(0)||!m["deleted"].Equals(0))continue;
                                options.Add(Convert.ToString(m["id"]));list.Items.Add("#"+m["id"]+" "+m["item"]+" × "+m["quantity"]);
                            }
                        }else foreach(string h in (IEnumerable)data["points"]){options.Add(h);list.Items.Add(h);}
                        ok.Enabled=options.Count>0;fields.Controls.Add(list);if(ok.Enabled)list.SelectedIndex=0;
                        values[k==2?"mail":"point"]=list;
                    }
                };
                mode.SelectedIndexChanged+=delegate{bind();};owner.SelectedIndexChanged+=delegate{bind();};
                bar.Controls.AddRange(new Control[]{mode,owner,fields,ok});f.Controls.Add(bar);bind();
                if(f.ShowDialog(this)!=DialogResult.OK)return null;
                string form="revision="+data["revision"]+"&action="+ops[mode.SelectedIndex]+"&owner="+people[owner.SelectedIndex]["id"];
                foreach(var p in values){
                    var list=p.Value as ComboBox;
                    form+="&"+p.Key+"="+Url(list==null?p.Value.Text:options[list.SelectedIndex]);
                }
                return form;
            }
        }
        void Listen(Connection c,int id)
        {
            int backoff=1000;
            while(!c.Stopped){
                try{
                    var r=c.Request("events");c.Stream=r;
                    using(var reply=r.GetResponse())
                    using(var lines=new StreamReader(reply.GetResponseStream(),Encoding.UTF8)){
                        string text;
                        while(!c.Stopped && (text=lines.ReadLine())!=null){
                            if(!text.StartsWith("data: ",StringComparison.Ordinal))continue;
                            Json data=Decode(text.Substring(6));backoff=1000;
                            Post(id,delegate{live.Add(Convert.ToInt32(data["online"]),Convert.ToInt32(data["heapMiB"]));
                                if(selected==0)Render(new Json[]{data});});
                        }
                    }
                }catch(Exception ex){
                    var error=Error(ex);
                    if(error.StartsWith("凭据",StringComparison.Ordinal)){
                        Post(id,delegate{Disconnect();info.Text=error;});return;
                    }
                    Post(id,delegate{info.Text=error+" 自动重连中。";});
                }
                if(!c.Stopped){Thread.Sleep(backoff);backoff=Math.Min(15000,backoff*2);}
            }
        }
        sealed class Plot : Control
        {
            readonly List<int> online=new List<int>(),heap=new List<int>();
            public Plot(){DoubleBuffered=true;BackColor=Slate;}
            public void Clear(){online.Clear();heap.Clear();Invalidate();}
            public void Add(int n,int m){online.Add(n);heap.Add(m);if(online.Count>40){online.RemoveAt(0);heap.RemoveAt(0);}Invalidate();}
            protected override void OnPaint(PaintEventArgs e)
            {
                base.OnPaint(e);int half=Width/2;
                PaintLine(e.Graphics,online,12,half-24,Mint,"在线角色");
                PaintLine(e.Graphics,heap,half+12,half-24,Color.LightSkyBlue,"JVM 堆 MiB");
            }
            void PaintLine(Graphics g,List<int> values,int x,int width,Color color,string text)
            {
                if(values.Count<1 || width<1)return;
                int max=1;foreach(int v in values)max=Math.Max(max,v);
                using(var brush=new SolidBrush(color))g.DrawString(text+"   "+values[values.Count-1],Font,brush,x,9);
                using(var pen=new Pen(color,2)){
                    for(int i=1;i<values.Count;i++)g.DrawLine(pen,
                        x+width*(i-1)/(values.Count-1),Height-13-values[i-1]*(Height-65)/max,
                        x+width*i/(values.Count-1),Height-13-values[i]*(Height-65)/max);
                }
            }
        }
        [STAThread] static void Main(){
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new GMApp());
        }
    }
}
