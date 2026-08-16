// OPCG 海贼王卡牌库 · 单文件 Go server
// 数据: op.db (SQLite, 全部 OPCG 卡 / 84 弹)
// 模板: templates/
// 静态: static/ (cards/, cards_sm/, css, svg)
package main

import (
	"bytes"
	"compress/gzip"
	"database/sql"
	"encoding/json"
	"fmt"
	"html/template"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

// ============================================================================
// 数据模型
// ============================================================================

type Card struct {
	CardID    string
	SetID     string
	SetName   string
	Number    string
	Name      string
	CardType  string // Leader / Character / Stage / Event / DON!!
	Colors    string // Red;Green
	Cost      string
	Power     string
	Counter   string
	Life      string
	Attr      string
	Subtypes  string
	Effect    string
	Rarity    string
	Variant   string
	ImageSm   string
	ImageLg   string
	Price     string
	Low       string
	Release   string
	Year      int
}

type SetRow struct {
	SetID       string
	SetName     string
	SetNameCN   string
	Series      string
	SeriesCN    string
	Release     string
	Year        int
	CardCnt     int
	EmptyStatus string // 空弹状态: "" 正常 / "unreleased" 未发售 / "nodata" 源无数据
}

type SidebarGroup struct {
	Series   string
	SeriesCN string
	Sets     []SetRow
}

type PageData struct {
	Title      string
	Sidebar    []SidebarGroup
	Active     string
	Total      int
	Filter     FilterState
	Cards      []Card
	Types      []string
	Colors     []string
	DetailCard *Card
}

type FilterState struct {
	Type     string
	Color    string
	Rarity   string
	Sort     string
	PriceMin float64
	PriceMax float64
	FavIDs   string
}

// 中文显示 -> 业务卡牌类型码
var typeLabelToCode = map[string]string{
	"全部": "",
	"领袖": "Leader",
	"角色": "Character",
	"舞台": "Stage",
	"事件": "Event",
	"咚卡": "DON!!",
}

// 颜色: 中文 <-> 英文
var colorZh = map[string]string{
	"Red": "红", "Green": "绿", "Blue": "蓝",
	"Purple": "紫", "Black": "黑", "Yellow": "黄",
}
var colorEn = map[string]string{
	"红": "Red", "绿": "Green", "蓝": "Blue",
	"紫": "Purple", "黑": "Black", "黄": "Yellow",
}

var db *sql.DB
var tmpl *template.Template
var buildStamp int64 = time.Now().Unix()
var staticDir string

const (
	pageSize = 30
	typeList = "全部,领袖,角色,舞台,事件,咚卡"
	colorLst = "红,绿,蓝,紫,黑,黄"
)

var typeOrder = map[string]int{
	"Leader": 0, "Character": 1, "Stage": 2, "Event": 3, "DON!!": 4,
}

func main() {
	var err error
	db, err = sql.Open("sqlite", "op.db?_journal=WAL&_cache_size=-10000&_synchronous=NORMAL")
	if err != nil {
		log.Fatal(err)
	}
	defer db.Close()
	db.SetMaxOpenConns(1)

	wd, _ := os.Getwd()
	log.Printf("Working dir: %s", wd)
	staticDir = filepath.Join(wd, "static")
	buildStamp = calcBuildStamp()

	tmpl = template.Must(template.New("").Funcs(funcMap).ParseGlob("templates/*.html"))

	mux := http.NewServeMux()
	mux.HandleFunc("GET /", handleCover)
	mux.HandleFunc("GET /app", handleHome)
	mux.HandleFunc("GET /cards", handleCardsPartial)
	mux.HandleFunc("GET /cards/{id}", handleCardDetail)
	mux.HandleFunc("GET /api/sets", handleSetsJSON)
	mux.HandleFunc("GET /api/favorites", handleFavoritesList)
	mux.HandleFunc("POST /api/favorites", handleFavoriteAdd)
	mux.HandleFunc("DELETE /api/favorites/{card_id}", handleFavoriteRemove)
	mux.HandleFunc("GET /sidebar", handleSidebar)
	mux.Handle("GET /static/", http.StripPrefix("/static/", http.FileServer(http.Dir(staticDir))))

	addr := ":8130"
	log.Printf("OPCG-海贼王卡牌库 → http://localhost%s", addr)
	if v := os.Getenv("DEBUG_NO_MIDDLEWARE"); v != "" {
		if err := http.ListenAndServe(addr, mux); err != nil {
			log.Fatal(err)
		}
	} else {
		handler := gzipMiddleware(cacheControlMiddleware(mux))
		if err := http.ListenAndServe(addr, handler); err != nil {
			log.Fatal(err)
		}
	}
}

// ============================================================================
// 中间件
// ============================================================================

func gzipMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !strings.Contains(r.Header.Get("Accept-Encoding"), "gzip") {
			next.ServeHTTP(w, r)
			return
		}
		gz, err := gzip.NewWriterLevel(w, gzip.BestSpeed)
		if err != nil {
			next.ServeHTTP(w, r)
			return
		}
		defer gz.Close()
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Vary", "Accept-Encoding")
		next.ServeHTTP(&gzipResponseWriter{Writer: gz, ResponseWriter: w}, r)
	})
}

type gzipResponseWriter struct {
	http.ResponseWriter
	Writer io.Writer
}

func (g *gzipResponseWriter) Write(b []byte) (int, error) { return g.Writer.Write(b) }

func cacheControlMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path := r.URL.Path
		switch {
		case strings.HasPrefix(path, "/static/"):
			w.Header().Set("Cache-Control", "public, max-age=2592000")
		case strings.HasPrefix(path, "/sidebar"), strings.HasPrefix(path, "/api/"):
			if strings.HasPrefix(path, "/api/favorites") {
				w.Header().Set("Cache-Control", "no-cache, must-revalidate")
			} else {
				w.Header().Set("Cache-Control", "public, max-age=300")
			}
		case path == "/cards" || path == "/app" || path == "/":
			w.Header().Set("Cache-Control", "no-cache, must-revalidate")
		}
		next.ServeHTTP(w, r)
	})
}

// ============================================================================
// 模板函数
// ============================================================================

var funcMap = template.FuncMap{
	// 卡牌类型中文
	"typeZh": func(t string) string {
		switch t {
		case "Leader":
			return "领袖"
		case "Character":
			return "角色"
		case "Stage":
			return "舞台"
		case "Event":
			return "事件"
		case "DON!!":
			return "咚卡"
		}
		return t
	},
	// 卡牌类型英文 (中文 -> 英文)
	"typeEn": func(t string) string {
		switch t {
		case "全部":
			return "All"
		case "领袖":
			return "Leader"
		case "角色":
			return "Character"
		case "舞台":
			return "Stage"
		case "事件":
			return "Event"
		case "咚卡":
			return "DON!!"
		}
		return t
	},
	// 稀有度中文
	"rarityZh": func(r string) string {
		switch strings.ToUpper(r) {
		case "L":
			return "领袖"
		case "C":
			return "普通"
		case "UC":
			return "非普通"
		case "R":
			return "稀有"
		case "SR":
			return "超稀有"
		case "SEC":
			return "特殊稀有"
		case "DON!!":
			return "咚卡"
		case "H":
			return "闪卡"
		case "SL":
			return "特殊闪"
		case "PC":
			return "冠军特典"
		}
		return r
	},
	// 颜色中文化 (单个)
	"colorZh": func(c string) string {
		if z, ok := colorZh[c]; ok {
			return z
		}
		return c
	},
	// 颜色英文化 (单个, 中文 -> 英文)
	"colorEn": func(c string) string {
		if e, ok := colorEn[c]; ok {
			return e
		}
		return c
	},
	// 颜色数组
	"colors": func(s string) []string {
		if s == "" {
			return nil
		}
		return strings.Split(s, ";")
	},
	// 特征数组
	"subs": func(s string) []string {
		if s == "" {
			return nil
		}
		return strings.Split(s, ";")
	},
	// 颜色徽章 CSS 类
	"colorClass": func(c string) string {
		en := c
		if z, ok := colorEn[c]; ok {
			en = z
		}
		return "c-" + strings.ToLower(en)
	},
	"formatPrice": func(s string) string {
		if s == "" {
			return "-"
		}
		f, err := strconv.ParseFloat(s, 64)
		if err != nil {
			return s
		}
		return fmt.Sprintf("$%.2f", f)
	},
	"formatPriceShort": func(s string) string {
		if s == "" {
			return ""
		}
		f, err := strconv.ParseFloat(s, 64)
		if err != nil {
			return s
		}
		if f < 1 {
			return fmt.Sprintf("%.0f¢", f*100)
		}
		return fmt.Sprintf("$%.0f", f)
	},
	"truncate": func(s string, n int) string {
		runes := []rune(s)
		if len(runes) > n {
			return string(runes[:n]) + "…"
		}
		return s
	},
	"hasVariant": func(v string) bool { return v != "" },
	"addOne":     func(i int) int { return i + 1 },
	"upper":      strings.ToUpper,
	"lower":      strings.ToLower,
	"isLocal": func(s string) bool {
		return strings.HasPrefix(s, "/static/")
	},
	"staticVer": func(p string) string {
		fp := filepath.Join(staticDir, strings.TrimPrefix(p, "/static/"))
		info, err := os.Stat(fp)
		if err != nil {
			return "?v=" + fmt.Sprint(buildStamp)
		}
		v := info.ModTime().Unix()
		if v < buildStamp {
			v = buildStamp
		}
		return fmt.Sprintf("?v=%d", v)
	},
	"assetVer": func() string {
		return fmt.Sprintf("?v=%d", buildStamp)
	},
	// 去掉效果文本里的 HTML 标签, 用于网格卡片摘要
	"stripHTML": func(s string) string {
		if s == "" {
			return ""
		}
		re := regexp.MustCompile(`<[^>]+>`)
		t := re.ReplaceAllString(s, " ")
		t = strings.ReplaceAll(t, "&nbsp;", " ")
		t = strings.ReplaceAll(t, "&amp;", "&")
		t = strings.ReplaceAll(t, "&lt;", "<")
		t = strings.ReplaceAll(t, "&gt;", ">")
		return strings.Join(strings.Fields(t), " ")
	},
	// key/value 对 -> map (模板内传子模板数据)
	"dict": func(values ...any) map[string]any {
		m := make(map[string]any)
		for i := 0; i < len(values)-1; i += 2 {
			if key, ok := values[i].(string); ok {
				m[key] = values[i+1]
			}
		}
		return m
	},
}

// ============================================================================
// 路由 handler
// ============================================================================

func handleHome(w http.ResponseWriter, r *http.Request) {
	pg := PageData{
		Title:   "OPCG-海贼王卡牌库",
		Sidebar: loadSidebar(),
		Active:  "all",
		Filter:  FilterState{Type: "全部", Sort: "number"},
	}
	cards, total := queryCards(pg.Filter, "", 0, pageSize, "")
	pg.Total = total
	data := map[string]any{
		"Title":    pg.Title,
		"Sidebar":  pg.Sidebar,
		"Active":   pg.Active,
		"Filter":   pg.Filter,
		"Total":    pg.Total,
		"Cards":    cards,
		"PageSize": pageSize,
		"Types":    strings.Split(typeList, ","),
		"Colors":   strings.Split(colorLst, ","),
	}
	if err := tmpl.ExecuteTemplate(w, "layout.html", data); err != nil {
		log.Printf("render home: %v", err)
	}
}

func handleCardsPartial(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	priceMin, _ := strconv.ParseFloat(q.Get("price_min"), 64)
	priceMax, _ := strconv.ParseFloat(q.Get("price_max"), 64)
	f := FilterState{
		Type:     defaultStr(q.Get("type"), "全部"),
		Color:    q.Get("color"),
		Rarity:   q.Get("rarity"),
		Sort:     defaultStr(q.Get("sort"), "number"),
		PriceMin: priceMin,
		PriceMax: priceMax,
		FavIDs:   q.Get("fav_ids"),
	}
	page, _ := strconv.Atoi(q.Get("page"))
	if page < 0 {
		page = 0
	}
	setID := q.Get("set_id")
	qSearch := q.Get("q")
	cards, total := queryCards(f, setID, page, pageSize, qSearch)

	// 空结果 + 指定了弹: 查该弹是否未发售 / 源无数据, 给出友好提示而非"没有匹配"
	var unreleased *SetUnreleased
	if total == 0 && setID != "" {
		unreleased = querySetUnreleased(setID)
	}

	data := map[string]any{
		"Cards":      cards,
		"Total":      total,
		"Page":       page,
		"PageSize":   pageSize,
		"HasMore":    (page+1)*pageSize < total,
		"Filter":     f,
		"SetID":      setID,
		"Unreleased": unreleased,
	}
	// 直接浏览器访问 (无 htmx header) — 渲染完整 layout 以便收藏链接
	if r.Header.Get("HX-Request") == "" {
		var buf bytes.Buffer
		if err := tmpl.ExecuteTemplate(&buf, "cards_partial.html", data); err != nil {
			log.Printf("render cards: %v", err)
			http.Error(w, err.Error(), 500)
			return
		}
		data["Sidebar"] = loadSidebar()
		data["Title"] = "OPCG-海贼王卡牌库"
		data["Active"] = setID
		data["Types"] = strings.Split(typeList, ",")
		data["Colors"] = strings.Split(colorLst, ",")
		data["CardsHTML"] = template.HTML(buf.String())
		if err := tmpl.ExecuteTemplate(w, "layout.html", data); err != nil {
			log.Printf("render layout: %v", err)
		}
		return
	}

	if err := tmpl.ExecuteTemplate(w, "cards_partial.html", data); err != nil {
		log.Printf("render cards: %v", err)
		http.Error(w, err.Error(), 500)
	}
}

func handleCardDetail(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	card, err := queryCardByID(id)
	if err != nil {
		http.Error(w, "card not found", 404)
		return
	}
	isHX := r.Header.Get("HX-Request") != ""
	if isHX {
		data := map[string]any{"Card": card}
		tmpl.ExecuteTemplate(w, "card_detail.html", data)
		return
	}
	pg := PageData{
		Title:   fmt.Sprintf("%s · OPCG-海贼王卡牌库", card.Name),
		Sidebar: loadSidebar(),
		Active:  "all",
		Filter:  FilterState{Type: "全部", Sort: "number"},
	}
	cards, total := queryCards(pg.Filter, "", 0, pageSize, "")
	pg.Total = total
	data := map[string]any{
		"Title":      pg.Title,
		"Sidebar":    pg.Sidebar,
		"Active":     pg.Active,
		"Filter":     pg.Filter,
		"Total":      pg.Total,
		"Cards":      cards,
		"PageSize":   pageSize,
		"Types":      strings.Split(typeList, ","),
		"Colors":     strings.Split(colorLst, ","),
		"DetailCard": card,
	}
	tmpl.ExecuteTemplate(w, "layout.html", data)
}

func handleCover(w http.ResponseWriter, r *http.Request) {
	if err := tmpl.ExecuteTemplate(w, "cover.html", nil); err != nil {
		log.Printf("render cover: %v", err)
	}
}

func handleSetsJSON(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(loadSidebar())
}

// ===== 收藏: 与 DB 同步 =====

func handleFavoritesList(w http.ResponseWriter, r *http.Request) {
	rows, err := db.Query("SELECT card_id FROM favorites ORDER BY created_at DESC")
	if err != nil {
		http.Error(w, err.Error(), 500)
		return
	}
	defer rows.Close()
	ids := []string{}
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err == nil {
			ids = append(ids, id)
		}
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(ids)
}

func handleFavoriteAdd(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Query().Get("card_id")
	if id == "" {
		http.Error(w, "card_id required", 400)
		return
	}
	_, err := db.Exec("INSERT OR IGNORE INTO favorites(card_id) VALUES(?)", id)
	if err != nil {
		http.Error(w, err.Error(), 500)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"ok": true, "card_id": id})
}

func handleFavoriteRemove(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("card_id")
	if id == "" {
		http.Error(w, "card_id required", 400)
		return
	}
	_, err := db.Exec("DELETE FROM favorites WHERE card_id=?", id)
	if err != nil {
		http.Error(w, err.Error(), 500)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"ok": true, "card_id": id})
}

func handleSidebar(w http.ResponseWriter, r *http.Request) {
	sidebar := loadSidebar()
	tmpl.ExecuteTemplate(w, "sidebar.html", sidebar)
}

func defaultStr(s, def string) string {
	if s == "" {
		return def
	}
	return s
}

// ============================================================================
// DB 查询
// ============================================================================

const cardCols = `c.card_id, c.set_id, c.set_name, c.card_number, c.card_name, c.card_type,
	c.colors, c.cost, c.power, c.counter, c.life, c.attributes, c.subtypes, c.rarity, c.variant,
	c.image_sm, c.image_lg, c.tcg_price, c.tcg_low, c.release_date, c.year`

// SetUnreleased 描述一个空弹: 未发售或源无数据
type SetUnreleased struct {
	SetID   string
	Release string
	Status  string // "unreleased" | "nodata"
}

func querySetUnreleased(setID string) *SetUnreleased {
	var rel sql.NullString
	var cnt sql.NullInt64
	if err := db.QueryRow(`SELECT release_date, card_count FROM sets WHERE set_id = ?`, setID).Scan(&rel, &cnt); err != nil {
		return nil
	}
	if !cnt.Valid || cnt.Int64 != 0 {
		return nil
	}
	u := &SetUnreleased{SetID: setID, Status: "nodata"}
	if rel.Valid {
		u.Release = rel.String
		if u.Release > time.Now().Format("2006-01-02") {
			u.Status = "unreleased"
		}
	}
	return u
}

func queryCards(f FilterState, setID string, page, size int, q string) ([]Card, int) {
	var (
		where []string
		args  []any
	)
	if setID != "" {
		where = append(where, "c.set_id = ?")
		args = append(args, setID)
	}
	if code, ok := typeLabelToCode[f.Type]; ok && code != "" {
		where = append(where, "c.card_type = ?")
		args = append(args, code)
	}
	if f.Color != "" {
		en := f.Color
		if e, ok := colorEn[en]; ok {
			en = e
		}
		// 多色卡 (如 "Red;Green") 用 LIKE 匹配任一个
		where = append(where, "c.colors LIKE ?")
		args = append(args, "%"+en+"%")
	}
	if f.Rarity != "" {
		where = append(where, "UPPER(c.rarity) = ?")
		args = append(args, strings.ToUpper(f.Rarity))
	}
	if f.PriceMin > 0 {
		where = append(where, "CAST(NULLIF(c.tcg_price, '') AS REAL) >= ?")
		args = append(args, f.PriceMin)
	}
	if f.PriceMax > 0 {
		where = append(where, "CAST(NULLIF(c.tcg_price, '') AS REAL) <= ?")
		args = append(args, f.PriceMax)
	}
	if f.FavIDs != "" {
		ids := strings.Split(f.FavIDs, ",")
		placeholders := make([]string, len(ids))
		for i, id := range ids {
			placeholders[i] = "?"
			args = append(args, id)
		}
		where = append(where, "c.card_id IN ("+strings.Join(placeholders, ",")+")")
	}
	if q != "" {
		like := "%" + q + "%"
		where = append(where, "(c.card_name LIKE ? OR c.card_number LIKE ? OR c.effect LIKE ? OR c.subtypes LIKE ?)")
		args = append(args, like, like, like, like)
	}
	whereSQL := ""
	if len(where) > 0 {
		whereSQL = "WHERE " + strings.Join(where, " AND ")
	}

	var total int
	if err := db.QueryRow("SELECT COUNT(*) FROM cards c "+whereSQL, args...).Scan(&total); err != nil {
		log.Printf("count: %v", err)
	}

	order := `ORDER BY
		CASE WHEN c.set_id LIKE '%pre%' OR c.set_id LIKE '%re%' OR c.set_id LIKE '%ann%'
		          OR c.set_id IN ('oppr','opcs','sd01','opdd','oprp','lt01','eb03') THEN 1 ELSE 0 END ASC,
		c.release_date ASC, c.set_id,
		CASE c.card_type WHEN 'Leader' THEN 0 WHEN 'Character' THEN 1 WHEN 'Stage' THEN 2 WHEN 'Event' THEN 3 ELSE 4 END,
		CAST(c.card_number AS INTEGER), c.card_number`
	switch f.Sort {
	case "price-desc":
		order = "ORDER BY CAST(NULLIF(c.tcg_price, '') AS REAL) DESC"
	case "price-asc":
		order = "ORDER BY CAST(NULLIF(c.tcg_price, '') AS REAL) ASC"
	case "name":
		order = "ORDER BY c.card_name"
	case "rarity":
		order = "ORDER BY c.rarity, c.card_name"
	}

	limit := size
	offset := page * size

	// 「全部」模式且无其他筛选时, 跨类型轮询混合
	interleaved := f.Type == "全部" && f.Color == "" && f.Rarity == "" &&
		f.PriceMin == 0 && f.PriceMax == 0 && f.FavIDs == "" && setID == "" &&
		f.Sort == "number" && q == ""

	if interleaved {
		groups := []string{"Leader", "Character", "Stage", "Event", "DON!!"}
		merged := make([]Card, 0, limit)
		cursors := make([]int, len(groups))
		for len(merged) < limit {
			added := 0
			for gi, st := range groups {
				if len(merged) >= limit {
					break
				}
				start := cursors[gi]
				end := start + 1
				if end > limit {
					end = limit
				}
				groupArgs := append([]any{}, args...)
				groupArgs = append(groupArgs, st, end-start, start)
				stWhere := whereSQL
				if stWhere == "" {
					stWhere = "WHERE c.card_type = ?"
				} else {
					stWhere = whereSQL + " AND c.card_type = ?"
				}
				qu := fmt.Sprintf("SELECT "+cardCols+` FROM cards c %s %s LIMIT ? OFFSET ?`, stWhere, order)
				rows, err := db.Query(qu, groupArgs...)
				if err != nil {
					log.Printf("interleaved query group %s: %v", st, err)
					continue
				}
				count := 0
				for rows.Next() {
					var c Card
					if err := scanCard(rows.Scan, &c); err != nil {
						continue
					}
					if len(merged) < limit {
						merged = append(merged, c)
						added++
					}
					count++
				}
				rows.Close()
				cursors[gi] += count
			}
			if added == 0 {
				break
			}
		}
		return merged, total
	}

	rows, err := db.Query(fmt.Sprintf("SELECT "+cardCols+` FROM cards c %s %s LIMIT ? OFFSET ?`, whereSQL, order), append(args, limit, offset)...)
	if err != nil {
		log.Printf("query: %v", err)
		return nil, 0
	}
	defer rows.Close()
	out := make([]Card, 0, limit)
	for rows.Next() {
		var c Card
		if err := scanCard(rows.Scan, &c); err != nil {
			log.Printf("scan: %v", err)
			continue
		}
		out = append(out, c)
	}
	return out, total
}

func scanCard(s func(...any) error, c *Card) error {
	return s(&c.CardID, &c.SetID, &c.SetName, &c.Number, &c.Name, &c.CardType,
		&c.Colors, &c.Cost, &c.Power, &c.Counter, &c.Life, &c.Attr, &c.Subtypes,
		&c.Rarity, &c.Variant, &c.ImageSm, &c.ImageLg, &c.Price, &c.Low, &c.Release, &c.Year)
}

func queryCardByID(id string) (*Card, error) {
	row := db.QueryRow("SELECT "+cardCols+` FROM cards c WHERE c.card_id = ?`, id)
	var c Card
	if err := scanCard(row.Scan, &c); err != nil {
		return nil, err
	}
	return &c, nil
}

func loadSidebar() []SidebarGroup {
	rows, err := db.Query(`
		SELECT s.set_series, s.set_id, s.set_name, COALESCE(NULLIF(s.set_name_cn,''), s.set_name),
		       s.release_date, s.year, s.card_count, s.set_series_cn
		FROM sets s
		ORDER BY s.release_date DESC, s.set_id
	`)
	if err != nil {
		log.Printf("load sidebar: %v", err)
		return nil
	}
	defer rows.Close()
	bySeries := map[string][]SetRow{}
	order := []string{}
	for rows.Next() {
		var s SetRow
		var cnt sql.NullInt64
		if err := rows.Scan(&s.Series, &s.SetID, &s.SetName, &s.SetNameCN, &s.Release, &s.Year, &cnt, &s.SeriesCN); err != nil {
			continue
		}
		if cnt.Valid {
			s.CardCnt = int(cnt.Int64)
		}
		// 空弹标记: 0 卡且已过发售日 → 源无数据; 0 卡且未到发售日 → 未发售
		if s.CardCnt == 0 {
			today := time.Now().Format("2006-01-02")
			if s.Release != "" && s.Release > today {
				s.EmptyStatus = "unreleased"
			} else {
				s.EmptyStatus = "nodata"
			}
		}
		if _, ok := bySeries[s.Series]; !ok {
			order = append(order, s.Series)
		}
		bySeries[s.Series] = append(bySeries[s.Series], s)
	}
	out := make([]SidebarGroup, 0, len(order))
	// 固定系列顺序: 补充包 > 起始卡组 > 活动特典 > 特典 > 其他
	rank := map[string]int{"Booster": 0, "Starter": 1, "Event": 2, "Promo": 3, "Other": 4}
	for _, series := range order {
		grp := SidebarGroup{Series: series, SeriesCN: series, Sets: bySeries[series]}
		for _, s := range bySeries[series] {
			if s.SeriesCN != "" {
				grp.SeriesCN = s.SeriesCN
				break
			}
		}
		out = append(out, grp)
	}
	// 按 rank 排序
	for i := 0; i < len(out); i++ {
		for j := i + 1; j < len(out); j++ {
			if rank[out[j].Series] < rank[out[i].Series] {
				out[i], out[j] = out[j], out[i]
			}
		}
	}
	return out
}

func calcBuildStamp() int64 {
	if staticDir == "" {
		return time.Now().Unix()
	}
	latest := time.Now().Unix()
	walk := func(rel string) {
		fp := filepath.Join(staticDir, rel)
		info, err := os.Stat(fp)
		if err != nil {
			return
		}
		if t := info.ModTime().Unix(); t > latest {
			latest = t
		}
	}
	walk("op.css")
	walk("jolly.svg")
	if matches, err := filepath.Glob("templates/*.html"); err == nil {
		for _, m := range matches {
			if info, err := os.Stat(m); err == nil {
				if t := info.ModTime().Unix(); t > latest {
					latest = t
				}
			}
		}
	}
	return latest
}
