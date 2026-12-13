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
    // Standalone Windows Desktop GM Management App (C# 5 / .NET Framework 4.0+, zero third-party deps).
    internal sealed class GMApp : Form
    {
        static readonly Color Night=Color.FromArgb(16,21,24), Slate=Color.FromArgb(24,34,38);
        static readonly Color Mint=Color.FromArgb(172,246,165), Amber=Color.FromArgb(245,194,107);
        static readonly string[] Keys={"live","players","characters","fairplay","tuning","world","backups","audit","patches","bans"};
        static readonly string[] Titles={"运行总览","在线会话","角色档案","公平性记录","参数倍率","活跃场景","备份校验","访问审计","补丁清单","封禁列表"};
        readonly string bookmarks=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "KritikaViewer","servers.txt");
        readonly ComboBox server=new ComboBox();
        readonly TextBox user=new TextBox(), password=new TextBox(), search=new TextBox();
        readonly Button login=new Button(), refresh=new Button(), lab=new Button(), gmBtn=new Button(), backupBtn=new Button();
        readonly Button[] tabs=new Button[10];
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
            public string Role,Csrf,Mode;
            public bool Practice { get { return Role=="SUPER_ADMIN" && Mode=="isolated-fixture"; } }
            public bool CanWrite { get { return (Role=="SUPER_ADMIN" || Role=="GM_OPERATOR") && Mode=="read-write"; } }
            public Connection(Uri root) { Root=root; }
            public HttpWebRequest Request(string suffix)
            {
                var r=(HttpWebRequest)WebRequest.Create(new Uri(Root,"api/"+suffix));
                r.Proxy=null; r.AllowAutoRedirect=false; r.Timeout=r.ReadWriteTimeout=8000;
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
        static string Url(string s) { return Uri.EscapeDataString(s ?? ""); }
        static bool IsAllowedHost(string host)
        {
            if(host=="127.0.0.1" || host=="localhost")return true;
            IPAddress ip;
            if(!IPAddress.TryParse(host,out ip) || ip.AddressFamily!=System.Net.Sockets.AddressFamily.InterNetwork)return false;
            byte[] b=ip.GetAddressBytes();
            return b[0]==10 || (b[0]==192 && b[1]==168) || (b[0]==172 && b[1]>=16 && b[1]<=31);
        }
        static Uri ParseServer(string input)
        {
            Uri u;
            if(!Uri.TryCreate(input.Trim(),UriKind.Absolute,out u) || u.Scheme!="http" ||
                !IsAllowedHost(u.Host) || u.Port<1024 ||
                u.UserInfo!="" || u.PathAndQuery!="/" || u.Fragment!="")
                throw new FormatException("仅接受本机或局域网地址（如 http://127.0.0.1:28080/ 或 192.168.x.x）");
            return u;
        }
        static void Style(Button b,string text)
        {
            b.Text=text;b.Width=112;b.Height=35;b.BackColor=Slate;b.ForeColor=Color.White;
            b.FlatStyle=FlatStyle.Flat;b.FlatAppearance.BorderColor=Color.FromArgb(54,72,76);
            b.Cursor=Cursors.Hand;
        }
        static void StyleInput(Control c,int width,string text)
        {
            c.Text=text;c.Width=width;c.BackColor=Night;c.ForeColor=Color.White;
            c.Margin=new Padding(4,7,4,0);
        }
        static Font PickUiFont(float size, FontStyle style)
        {
            string[] candidates = { "Microsoft YaHei UI", "Microsoft YaHei", "SimSun", "Tahoma" };
            try {
                using (var installed = new System.Drawing.Text.InstalledFontCollection())
                    foreach (string want in candidates)
                        foreach (FontFamily fam in installed.Families)
                            if (string.Equals(fam.Name, want, StringComparison.OrdinalIgnoreCase))
                                return new Font(want, size, style);
            } catch { }
            return new Font(SystemFonts.MessageBoxFont.FontFamily, size, style);
        }
        public GMApp()
        {
            Text="Kritika  /  GM 实时运营管理端";AutoScaleMode=AutoScaleMode.Dpi;
            StartPosition=FormStartPosition.CenterScreen;Size=new Size(1280,780);MinimumSize=new Size(880,600);
            Font=PickUiFont(10f, FontStyle.Regular);BackColor=Night;ForeColor=Color.White;
            Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            var top=new FlowLayoutPanel { Dock=DockStyle.Top,AutoSize=true,Padding=new Padding(14),BackColor=Slate };
            var save=new Button();Style(save,"收藏地址"); Style(login,"连接");
            StyleInput(server,240,"http://127.0.0.1:28080/");StyleInput(user,108,"admin");StyleInput(password,195,"");
            password.UseSystemPasswordChar=true;
            server.AccessibleName="服务器地址";user.AccessibleName="账号";password.AccessibleName="管理员口令";
            top.Controls.AddRange(new Control[]{server,save,user,password,login});
            LoadBookmarks();save.Click+=delegate{SaveBookmark();};login.Click+=delegate{Link();};
            var nav=new FlowLayoutPanel { Dock=DockStyle.Left,Width=188,Padding=new Padding(10),
                FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true };
            for(int i=0;i<tabs.Length;i++){
                int j=i;var b=tabs[i]=new Button();
                string num=(j<9?"0":"")+(j+1);
                Style(b,"  "+num+"   "+Titles[i]);b.Width=150;
                b.Height=42;b.Enabled=false;b.TextAlign=ContentAlignment.MiddleLeft;
                b.Click+=delegate{SelectTab(j);};nav.Controls.Add(b);
            }
            var surface=new Panel { Dock=DockStyle.Fill,Padding=new Padding(18) };
            var bar=new FlowLayoutPanel{Dock=DockStyle.Top,AutoSize=true,Padding=new Padding(0,0,0,12)};
            title.Font=new Font(Font.FontFamily,16,FontStyle.Bold);title.AutoSize=true;title.ForeColor=Mint;
            title.Margin=new Padding(0,4,20,0);title.Text="GM 实时管理控制台";
            StyleInput(search,215,"");search.AccessibleName="角色名或 ID";search.Visible=false;
            Style(refresh,"刷新");refresh.Enabled=false;refresh.Click+=delegate{ReadView(null);};
            Style(gmBtn,"GM 操作");gmBtn.Visible=false;gmBtn.ForeColor=Mint;gmBtn.FlatAppearance.BorderColor=Mint;
            gmBtn.Click+=delegate{OpenGmDialog();};
            Style(backupBtn,"立即备份 WAL");backupBtn.Width=124;backupBtn.Visible=false;backupBtn.ForeColor=Amber;
            backupBtn.Click+=delegate{RunQuickGm("action=backup","在线 WAL 备份");};
            Style(lab,"隔离演练");lab.Visible=false;lab.Click+=delegate{Rehearse(null);};
            bar.Controls.AddRange(new Control[]{title,search,refresh,gmBtn,backupBtn,lab});
            live.Dock=DockStyle.Top;live.Height=176;
            SetupGrid();
            surface.Controls.Add(grid);surface.Controls.Add(live);surface.Controls.Add(bar);
            info.Dock=DockStyle.Bottom;info.Height=44;info.Padding=new Padding(18,8,0,0);
            info.Text="输入本次启动管理员口令连接自建服。仅收藏地址，不保存口令。";
            Controls.Add(surface);Controls.Add(nav);Controls.Add(info);Controls.Add(top);
            FormClosing+=delegate{quitting=true;Disconnect();};AcceptButton=login;
        }
        void SetupGrid()
        {
            grid.Dock=DockStyle.Fill;grid.AllowUserToAddRows=false;grid.AllowUserToDeleteRows=false;
            grid.ReadOnly=true;grid.RowHeadersVisible=false;grid.BorderStyle=BorderStyle.None;
            grid.SelectionMode=DataGridViewSelectionMode.FullRowSelect;grid.MultiSelect=false;
            grid.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.DisplayedCells;
            grid.BackgroundColor=Night;grid.DefaultCellStyle.BackColor=Slate;grid.GridColor=Night;
            grid.DefaultCellStyle.ForeColor=Color.WhiteSmoke;grid.DefaultCellStyle.SelectionBackColor=Color.Teal;
            grid.EnableHeadersVisualStyles=false;grid.RowTemplate.Height=35;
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
        string SelectedCell(string col)
        {
            if(grid.CurrentRow==null || !grid.Columns.Contains(col))return "";
            var v=grid.CurrentRow.Cells[col].Value;
            return v==null?"":Convert.ToString(v);
        }
        void LoadBookmarks()
        {
            try{
                if(File.Exists(bookmarks))foreach(var s in File.ReadAllLines(bookmarks))
                    if(server.Items.Count<32)server.Items.Add(ParseServer(s).AbsoluteUri);
            }catch(Exception){info.Text="地址收藏加载失败，仍可直接输入服务器地址。";}
        }
        void SaveBookmark()
        {
            try{
                string addr=ParseServer(server.Text).AbsoluteUri;
                if(!server.Items.Contains(addr)&&server.Items.Count<32)server.Items.Add(addr);
                var list=new List<string>();foreach(string s in server.Items)list.Add(s);
                Directory.CreateDirectory(Path.GetDirectoryName(bookmarks));
                File.WriteAllLines(bookmarks,list);info.Text="已保存服务器地址";
            }catch(Exception){info.Text="无法收藏：请检查本机或局域网地址格式。";}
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
            if(web==null||web.Response==null)return "连接失败。请核对服务器地址与启动状态。";
            using(var r=(HttpWebResponse)web.Response){
                if((int)r.StatusCode==403)return "当前身份或模式无权执行此操作。";
                if((int)r.StatusCode==401)return "凭据无效或会话已过期。";
                if((int)r.StatusCode==400)return "参数校验未通过，请核对输入范围。";
                if((int)r.StatusCode==429)return "请求频繁，请稍后重试。";
                return "HTTP "+(int)r.StatusCode;
            }
        }
        void Link()
        {
            if(active!=null){Disconnect();return;}
            Connection c;
            try{c=new Connection(ParseServer(server.Text));}catch(FormatException e){info.Text=e.Message;return;}
            int id=++generation;login.Enabled=false;
            string form="user="+Url(user.Text)+"&password="+Url(password.Text);password.Clear();
            ThreadPool.QueueUserWorkItem(delegate{
                try{
                    var result=c.Call("login",form);
                    c.Role=(string)result["role"];c.Csrf=(string)result["csrf"];c.Mode=(string)result["mode"];
                    Post(id,delegate{
                        active=c;lab.Visible=c.Practice;lab.Enabled=true;
                        gmBtn.Visible=c.CanWrite;gmBtn.Enabled=c.CanWrite;
                        login.Enabled=refresh.Enabled=true;login.Text="退出";AcceptButton=refresh;
                        user.Enabled=server.Enabled=password.Enabled=false;
                        for(int j=0;j<tabs.Length;j++)tabs[j].Enabled=c.Role!="VIEWER"||j==0||j==4||j==5||j==8;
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
            lab.Visible=gmBtn.Visible=backupBtn.Visible=false;
            info.Text="已断开";refresh.Enabled=false;grid.Columns.Clear();live.Clear();
        }
        void SelectTab(int i)
        {
            selected=i;title.Text=Titles[i];search.Visible=i==2;live.Visible=i==0;
            backupBtn.Visible=active!=null && active.CanWrite && active.Role=="SUPER_ADMIN" && i==6;
            for(int j=0;j<tabs.Length;j++)tabs[j].ForeColor=j==i?Mint:Color.WhiteSmoke;
            ReadView(null);
        }
        void ReadView(string detailKey)
        {
            int id=generation,revisionAtRequest=++revision;var c=active;if(c==null)return;
            string view=detailKey==null?Keys[selected]:
                (selected==6?"inspect&manifest=":"inventory&id=")+Url(detailKey);
            if(selected==2 && detailKey==null)view+="&q="+Url(search.Text);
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
            string modeTxt=active.Practice?"临时演练":(active.CanWrite?"GM 读写":"只读");
            info.Text=active.Role+" · "+modeTxt+" · "+grid.Rows.Count+" 条记录 · "+DateTime.Now.ToLongTimeString()+
                (selected==1||selected==2?" · 双击角色查看背包":
                 selected==6 && active.Role=="SUPER_ADMIN" && grid.Columns.Contains("manifest")?" · 双击清单逐块复核":"");
        }
        void RunQuickGm(string form,string label)
        {
            int id=generation;var c=active;if(c==null || !c.CanWrite)return;
            gmBtn.Enabled=backupBtn.Enabled=false;info.Text="正在执行 "+label+"…";
            ThreadPool.QueueUserWorkItem(delegate{
                try{
                    Json res=c.Call("gm",form);
                    Post(id,delegate{
                        gmBtn.Enabled=backupBtn.Enabled=true;
                        ReadView(null);
                        info.Text=label+" 已完成 · 审计 #"+(res.ContainsKey("auditId")?Convert.ToString(res["auditId"]):"OK");
                    });
                }catch(Exception ex){
                    string msg=Error(ex);
                    Post(id,delegate{gmBtn.Enabled=backupBtn.Enabled=true;info.Text=label+" 失败："+msg;});
                }
            });
        }
        void OpenGmDialog()
        {
            var c=active;if(c==null || !c.CanWrite)return;
            var ops=new List<string>{"edit_character","send_mail","recall_mail","rates","kick","mute","ban","unban","broadcast"};
            var names=new List<string>{"编辑角色（等级/金币/点券/VIP）","GM 发放邮件/道具（0=全服）","撤回未领 GM 邮件",
                "热更新倍率/公平性阈值","在线踢人下线","禁言 / 解禁","封禁账号/角色/IP","按编号一键解封","全服系统广播"};
            if(c.Role=="SUPER_ADMIN"){
                ops.Add("backup");names.Add("立即执行在线 WAL 备份");
                ops.Add("rollback");names.Add("按回滚令牌一键撤销");
            }
            int defOp=0;
            if(selected==4)defOp=3;else if(selected==1)defOp=4;else if(selected==3||selected==9)defOp=6;
            else if(selected==5)defOp=8;else if(selected==6 && c.Role=="SUPER_ADMIN")defOp=9;
            else if(selected==7 && c.Role=="SUPER_ADMIN")defOp=10;

            string selId=SelectedCell("id"), selOwner=SelectedCell("owner"), selKey=SelectedCell("key"),
                   selVal=SelectedCell("default"), selTok=SelectedCell("rollback_token"),
                   selLevel=SelectedCell("level"), selGold=SelectedCell("gold");

            using(var f=new Form()){
                f.Text="Kritika GM 实时控制台 · "+c.Role;
                f.Size=new Size(680,450);f.BackColor=Night;f.ForeColor=Mint;f.Font=Font;
                f.StartPosition=FormStartPosition.CenterParent;
                var root=new FlowLayoutPanel{Dock=DockStyle.Fill,Padding=new Padding(16)};
                var pick=new ComboBox{Width=460,DropDownStyle=ComboBoxStyle.DropDownList};
                pick.Items.AddRange(names.ToArray());pick.SelectedIndex=Math.Min(defOp,names.Count-1);
                var fields=new FlowLayoutPanel{Width=610,Height=265,AutoScroll=true};
                var go=new Button{DialogResult=DialogResult.OK};Style(go,"立即执行");go.ForeColor=Mint;
                var cancel=new Button{DialogResult=DialogResult.Cancel};Style(cancel,"取消");
                var inputs=new Dictionary<string,Control>();
                Action<string,string,string> addBox=(k,lbl,val)=>{
                    var tb=new TextBox();StyleInput(tb,170,val);
                    fields.Controls.Add(new Label{Text=lbl,Width=125,Margin=new Padding(4,9,0,0),ForeColor=Color.WhiteSmoke});
                    inputs[k]=tb;fields.Controls.Add(tb);
                };
                Action<string,string,string[]> addDrop=(k,lbl,items)=>{
                    var cb=new ComboBox{Width=170,DropDownStyle=ComboBoxStyle.DropDownList,BackColor=Night,ForeColor=Color.White};
                    cb.Items.AddRange(items);if(cb.Items.Count>0)cb.SelectedIndex=0;
                    fields.Controls.Add(new Label{Text=lbl,Width=125,Margin=new Padding(4,9,0,0),ForeColor=Color.WhiteSmoke});
                    inputs[k]=cb;fields.Controls.Add(cb);
                };
                Action rebuild=delegate{
                    fields.Controls.Clear();inputs.Clear();
                    string op=ops[pick.SelectedIndex];
                    if(op=="edit_character"){
                        addBox("id","角色 ID",selId!=""?selId:"1");addBox("level","等级(留空不改)",selLevel);
                        addBox("gold","金币(留空不改)",selGold);addBox("cash_point","点券(留空不改)","");
                        addBox("vip_step","VIP(留空不改)","");
                    }else if(op=="send_mail"){
                        addBox("owner","角色 ID(0=全服)",selId!=""?selId:"0");addBox("title","邮件标题","GM 发放奖励");
                        addBox("message","邮件正文","自建服管理员发放");addBox("gold","附带金币","0");
                        addBox("item","物品 ID(可空)","");addBox("qty","物品数量","1");
                    }else if(op=="recall_mail"){
                        addBox("mail_id","邮件 ID","");
                    }else if(op=="rates"){
                        addDrop("key","配置项",new string[]{"experience","gold","drop","enhance","raid","water","fishing","fatigue","enforce","observe","correct","quarantine","suspend"});
                        if(selKey!=""){var cb=(ComboBox)inputs["key"];int idx=cb.Items.IndexOf(selKey);if(idx>=0)cb.SelectedIndex=idx;}
                        addBox("value","新数值",selVal!=""?selVal:"1");
                    }else if(op=="kick"){
                        addDrop("target_type","目标类型",new string[]{"CHARACTER","ACCOUNT","IP"});
                        addBox("target_value","目标标识",selId);
                    }else if(op=="mute"){
                        addBox("id","角色 ID",selId!=""?selId:"1");addBox("seconds","禁言秒(0=解禁)","300");
                    }else if(op=="ban"){
                        addDrop("target_type","封禁类型",new string[]{"ACCOUNT","CHARACTER","IP"});
                        addBox("target_value","目标标识",selOwner!=""?selOwner:selId);
                        addBox("duration","时长秒(0=永久)","3600");addBox("reason","封禁原因","公平性校验/GM 处置");
                    }else if(op=="unban"){
                        addBox("ban_id","封禁记录 ID",selId);
                    }else if(op=="broadcast"){
                        addBox("message","全服公告","服务器运行正常，祝游戏愉快！");
                    }else if(op=="backup"){
                        fields.Controls.Add(new Label{Width=560,Height=60,ForeColor=Color.WhiteSmoke,Text="将通过 SaveGuardian 立即执行在线去重 WAL 备份快照，不中断玩家连接。"});
                    }else if(op=="rollback"){
                        addBox("token","回滚令牌",selTok);
                    }
                };
                pick.SelectedIndexChanged+=delegate{rebuild();};
                root.Controls.AddRange(new Control[]{pick,fields,go,cancel});f.Controls.Add(root);rebuild();
                if(f.ShowDialog(this)!=DialogResult.OK)return;
                string opChosen=ops[pick.SelectedIndex];
                var sb=new StringBuilder("action="+Url(opChosen));
                foreach(var kv in inputs){
                    string val=kv.Value.Text.Trim();
                    if(opChosen=="edit_character" && kv.Key!="id" && val=="")continue;
                    sb.Append("&").Append(kv.Key).Append("=").Append(Url(val));
                }
                RunQuickGm(sb.ToString(),names[pick.SelectedIndex]);
            }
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
