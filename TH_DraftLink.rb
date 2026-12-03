# encoding: UTF-8
#
# TH_DraftLink.rb - cầu nối SketchUp <-> ứng dụng TH Draft
#
# * Xuất vật thể đang chọn (hình học + kích thước thật, đơn vị mm) ra
#   ~/THDraft/live.thmodel.json để TH Draft đọc và tự cập nhật.
# * "Liên kết trực tiếp": SketchUp lắng nghe yêu cầu từ TH Draft (menu Kết nối SketchUp >
#   Yêu cầu SketchUp xuất lại) và tự xuất lại đúng các vật thể đã gửi lần trước.
#
# Cài đặt: chép file này vào thư mục Plugins của SketchUp, khởi động lại SketchUp.
# Menu: Extensions > TH Draft (liên kết).

require 'sketchup.rb'
require 'json'
require 'fileutils'

module TH
  module DraftLink
    LINK_DIR = File.join(Dir.home, 'THDraft')
    LIVE     = File.join(LINK_DIR, 'live.thmodel.json')
    REQUEST  = File.join(LINK_DIR, 'request.flag')
    APP_INFO = File.join(LINK_DIR, 'app.txt')
    MAX_TRIS = 400_000
    MM       = 25.4

    @timer = nil
    @last_pids = []
    @launched = false

    def self.mm(p)
      [(p.x * MM).round(2), (p.y * MM).round(2), (p.z * MM).round(2)]
    end

    def self.targets(model)
      model.selection.select { |e| e.is_a?(Sketchup::Group) || e.is_a?(Sketchup::ComponentInstance) }
    end

    def self.name_of(e)
      n = e.name.to_s
      n = e.definition.name.to_s if n.empty? && e.respond_to?(:definition)
      n.empty? ? 'Chi tiết' : n
    end

    def self.visible?(e)
      return false if e.respond_to?(:hidden?) && e.hidden?
      return false if e.respond_to?(:layer) && e.layer && !e.layer.visible?
      true
    end

    # Duyệt đệ quy, gom cạnh + tam giác vào part (toạ độ thế giới, mm)
    def self.walk(entities, t, part)
      entities.each do |e|
        next unless visible?(e)
        case e
        when Sketchup::Edge
          next if e.soft? || e.smooth?
          part[:edges] << (mm(t * e.start.position) + mm(t * e.end.position))
        when Sketchup::Face
          mesh = e.mesh(0)
          mesh.polygons.each do |poly|
            next unless poly.size == 3
            pts = poly.map { |i| t * mesh.point_at(i.abs) }
            part[:tris] << pts.flat_map { |p| mm(p) }
            @tri_count += 1
          end
        when Sketchup::Group
          walk(e.entities, t * e.transformation, part)
        when Sketchup::ComponentInstance
          walk(e.definition.entities, t * e.transformation, part)
        end
      end
    end

    def self.new_part(name)
      { name: name, edges: [], tris: [] }
    end

    def self.finish_bounds(part)
      pts = part[:edges].flat_map { |e| [e[0, 3], e[3, 3]] } +
            part[:tris].flat_map { |t| [t[0, 3], t[3, 3], t[6, 3]] }
      return nil if pts.empty?
      part[:bounds] = {
        min: (0..2).map { |i| pts.map { |p| p[i] }.min },
        max: (0..2).map { |i| pts.map { |p| p[i] }.max }
      }
      part
    end

    # Mỗi chi tiết con (group/component) trực tiếp của vật thể = 1 "part" (dùng cho bảng kê + dim chuỗi)
    def self.build_parts(sel)
      parts = []
      if sel.size == 1
        e0 = sel.first
        ents = e0.is_a?(Sketchup::Group) ? e0.entities : e0.definition.entities
        loose = new_part('(thân)')
        ents.each do |c|
          next unless visible?(c)
          if c.is_a?(Sketchup::Group) || c.is_a?(Sketchup::ComponentInstance)
            part = new_part(name_of(c))
            walk([c], e0.transformation, part)
            parts << part
          else
            walk([c], e0.transformation, loose)
          end
        end
        parts.unshift(loose) unless loose[:edges].empty? && loose[:tris].empty?
        parts = [new_part(name_of(e0)).tap { |p| walk([e0], Geom::Transformation.new, p) }] if parts.empty?
      else
        sel.each do |e|
          part = new_part(name_of(e))
          walk([e], Geom::Transformation.new, part)
          parts << part
        end
      end
      parts.map { |p| finish_bounds(p) }.compact
    end

    def self.sections(model)
      model.entities.grep(Sketchup::SectionPlane).map do |sp|
        a, b, c, d = sp.get_plane
        n = Geom::Vector3d.new(a, b, c)
        len = n.length
        n = n.normalize
        pt = ORIGIN.offset(n, -d / len)
        { point: mm(pt), normal: [n.x, n.y, n.z] }
      end
    end

    def self.export(sel = nil, quiet = false)
      model = Sketchup.active_model
      sel ||= targets(model)
      if sel.empty?
        UI.messagebox('Hãy chọn Group/Component cần gửi sang TH Draft.') unless quiet
        return false
      end
      @tri_count = 0
      parts = build_parts(sel)
      if parts.empty?
        UI.messagebox('Vật thể không có hình học để xuất.') unless quiet
        return false
      end
      if @tri_count > MAX_TRIS
        return false unless quiet || UI.messagebox("Mô hình có #{@tri_count} mặt, TH Draft sẽ tính chậm. Vẫn xuất?", MB_YESNO) == IDYES
      end
      mins = (0..2).map { |i| parts.map { |p| p[:bounds][:min][i] }.min }
      maxs = (0..2).map { |i| parts.map { |p| p[:bounds][:max][i] }.max }
      data = {
        format: 'THMODEL', version: 1, units: 'mm',
        name: (sel.size == 1 ? name_of(sel.first) : File.basename(model.path.to_s, '.skp')),
        exported: Time.now.strftime('%Y-%m-%d %H:%M:%S'),
        pids: sel.map(&:persistent_id),
        bounds: { min: mins, max: maxs },
        parts: parts, sections: sections(model)
      }
      FileUtils.mkdir_p(LINK_DIR)
      tmp = LIVE + '.tmp'
      File.open(tmp, 'w:UTF-8') { |f| f.write(JSON.generate(data)) }
      File.delete(LIVE) if File.exist?(LIVE)
      File.rename(tmp, LIVE)
      @last_pids = data[:pids]
      Sketchup.status_text = "Đã gửi sang TH Draft: #{parts.size} chi tiết, #{@tri_count} mặt."
      true
    rescue StandardError => e
      puts "[TH Draft] #{e.class}: #{e.message}"
      puts e.backtrace.first(6)
      UI.messagebox("Lỗi khi xuất dữ liệu:\n#{e.message}") unless quiet
      false
    end

    def self.send_to_app
      return unless export
      launch_app unless @launched
    end

    def self.launch_app
      unless File.exist?(APP_INFO)
        UI.messagebox("Chưa tìm thấy TH Draft. Hãy chạy ứng dụng (chay_THDraft.bat) một lần để kết nối.\n" \
                      "Dữ liệu đã được lưu tại:\n#{LIVE}")
        return
      end
      lines = File.readlines(APP_INFO, encoding: 'UTF-8').map(&:strip)
      py = lines[0].to_s
      script = lines[1].to_s
      if script.empty?                       # TH Draft dạng .exe
        pid = Process.spawn(py, chdir: File.dirname(py))
      else
        if Sketchup.platform == :platform_win
          pyw = py.sub(/python\.exe\z/i, 'pythonw.exe')
          py = pyw if File.exist?(pyw)
        end
        pid = Process.spawn(py, script, chdir: File.dirname(script))
      end
      Process.detach(pid)
      @launched = true
    rescue StandardError => e
      UI.messagebox("Không mở được TH Draft: #{e.message}")
    end

    # ---- liên kết trực tiếp: TH Draft yêu cầu SketchUp xuất lại ----
    def self.check_request
      return unless File.exist?(REQUEST)
      File.delete(REQUEST) rescue nil
      model = Sketchup.active_model
      ents = @last_pids.map do |pid|
        model.respond_to?(:find_entity_by_persistent_id) ? model.find_entity_by_persistent_id(pid) : nil
      end.compact
      ents = targets(model) if ents.empty?
      export(ents, true)
    end

    def self.toggle_link
      if @timer
        UI.stop_timer(@timer)
        @timer = nil
      else
        @timer = UI.start_timer(1.5, true) { check_request }
      end
    end

    unless file_loaded?(__FILE__)
      c1 = UI::Command.new('Gửi sang TH Draft') { send_to_app }
      c1.tooltip = 'Xuất vật thể đang chọn sang ứng dụng TH Draft'
      c2 = UI::Command.new('Liên kết trực tiếp') { toggle_link }
      c2.tooltip = 'Cho phép TH Draft yêu cầu SketchUp xuất lại dữ liệu'
      c2.set_validation_proc { @timer ? MF_CHECKED : MF_UNCHECKED }
      c3 = UI::Command.new('Mở TH Draft') { launch_app }
      menu = UI.menu('Extensions').add_submenu('TH Draft (liên kết)')
      menu.add_item(c1)
      menu.add_item(c2)
      menu.add_item(c3)
      file_loaded(__FILE__)
    end
  end
end
